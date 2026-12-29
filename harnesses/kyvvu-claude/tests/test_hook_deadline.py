"""Closed-mode hooks must answer before Claude discards timed-out output."""

import json
import socket
import threading
import time

import pytest

from kyvvu_claude import config, hooks, serve_process, session
from kyvvu_claude.serve_client import ServeClient


@pytest.mark.parametrize('stall', ['rpc', 'startup-then-rpc', 'concurrent-start'])
def test_total_deadline_returns_closed_denial(tmp_path, socket_dir, monkeypatch, stall):
    config.save(config.Config(agent_id='agent', fail_mode='closed', enforce=True), tmp_path)
    # Scale the installed timeout; production uses the same shared constant.
    monkeypatch.setattr(hooks, 'HOOK_TIMEOUTS', {'PreToolUse': 0.3})
    results = []
    event = json.dumps({'hook_event_name': 'PreToolUse', 'session_id': 'session'})
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock = socket_dir / 'stalled.sock'
    server.bind(str(sock))
    server.listen(2)
    token = tmp_path / 'token'
    token.write_text('test-only-token')
    client = ServeClient(sock, token)

    if stall in {'rpc', 'startup-then-rpc'}:
        # A real socket accepts the connection but never sends an HTTP answer.
        def start(*args):
            if stall == 'startup-then-rpc':
                time.sleep(0.15)
            return client

        monkeypatch.setattr(serve_process, 'reuse', start)
    else:
        # Both callers must yield to the same in-flight SessionStart claim.
        paths = serve_process._paths(tmp_path, 'session')
        paths.claim.parent.mkdir(parents=True, exist_ok=True)
        paths.claim.touch()
    callers = [threading.Thread(target=lambda: results.append(hooks.handle_hook(event, tmp_path))) for _ in range(2)]
    started = time.monotonic()
    try:
        with session._FileLock(session._lock_path('session', tmp_path)):
            for caller in callers:
                caller.start()
            for caller in callers:
                caller.join(0.6)
            assert len(results) == 2, 'hooks exceeded the total deadline'
            assert time.monotonic() - started < hooks.HOOK_TIMEOUTS['PreToolUse']
            for result in results:
                assert result['hookSpecificOutput']['permissionDecision'] == 'deny'
                # RPC socket expiry and total-budget expiry both fail closed.
                assert result['hookSpecificOutput']['permissionDecisionReason']
    finally:
        server.close()
        for caller in callers:
            caller.join(3)


@pytest.mark.parametrize('stall', ['rpc', 'concurrent-start'])
def test_hook_command_emits_denial_json_and_exits_before_host_timeout(tmp_path, socket_dir, stall):
    import os
    import subprocess
    import sys

    config.save(config.Config(agent_id='agent', fail_mode='closed', enforce=True), tmp_path)
    probe = '''
import sys
import socket
from pathlib import Path
from kyvvu_claude import hooks, serve_process, session
from kyvvu_claude.serve_client import ServeClient
from kyvvu_claude.hook_entry import main
root = Path(sys.argv[1])
hooks.HOOK_TIMEOUTS['PreToolUse'] = 0.3
hooks.config.CONFIG_DIR = root
if sys.argv[2] == 'rpc':
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    path = Path(sys.argv[3]) / 'stall.sock'
    server.bind(str(path))
    server.listen(1)
    token = root / 'token'
    token.write_text('test-only-token')
    client = ServeClient(path, token)
    serve_process.reuse = lambda *args: client
else:
    paths = serve_process._paths(root, 'session')
    paths.claim.parent.mkdir(parents=True, exist_ok=True)
    paths.claim.touch()
    lock = session._FileLock(session._lock_path('session', root))
    lock.__enter__()
main()
'''
    result = subprocess.run(  # noqa: S603 - fixed interpreter probe in an isolated test directory
        [sys.executable, '-c', probe, str(tmp_path), stall, str(socket_dir)],
        input=json.dumps({'hook_event_name': 'PreToolUse', 'session_id': 'session'}),
        capture_output=True, text=True, timeout=2, check=False,
        env={**os.environ, 'HOME': str(tmp_path)},
    )
    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)['hookSpecificOutput']['permissionDecision'] == 'deny'
