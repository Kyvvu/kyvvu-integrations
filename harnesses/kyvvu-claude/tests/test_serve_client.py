"""The hook-to-``kyvvu-serve`` client, against the real server it talks to.

The per-session design specifies that ``kyvvu-serve`` owns the one long-lived
engine runner for a Claude session, and that the Claude hooks are short-lived
AAG emitters: each hook maps its event to a Behavior client-side and calls
``POST /evaluate``, ``/record`` and ``/end_task`` on ``kyvvu-serve`` over a
mode-0600 Unix socket with a per-install token, keeping no journal of its
own. The hooks need exactly one way to make those calls, and that client must
stay cheap to import on the hook path: stdlib HTTP/1.1 over AF_UNIX, with no
httpx or FastAPI import at hook time. That cost is asserted here too: a
subprocess imports the module on its own and must not have paid for either.

These tests run a real ``kyvvu-serve --policy-file <manifest> --uds
<tmp>/s.sock --token-file <tmp>/t`` server in its own process — the very
application the hooks will reach — and assert what a hook would see through
``kyvvu_claude.serve_client``:

- ``health()`` returns the server's status, token-authenticated;
- after recording the ``task.start`` the mapper emits for a SessionStart,
  evaluating the benign Bash behavior a PreToolUse hook builds comes back
  ``allow`` with the policies that judged it, and ending the task succeeds;
- a wrong token is refused with ``ServeRejected`` carrying status 401;
- a missing socket raises ``ServeUnreachable`` well inside the call's
  timeout, leaving the mapping of that to the configured fail_mode to the
  caller;
- recording against an unopened task raises ``ServeRejected`` with status
  409.

The test policy source is a manifest, not ``--baseline``: the bundled
baseline blocks every ``step.exec``, so the benign Bash call these tests
evaluate could never come back ``allow``.
"""

from __future__ import annotations

import os
import http.client
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest
import uvicorn
from kyvvu_engine import AgentProfile, KyvvuRunner

from kyvvu_claude.serve_client import (
    RecordResult,
    ServeClient,
    ServeRejected,
    ServeUnreachable,
)

_MANIFEST = """\
name: Allow-exec client test set
version: "1.0.0"
policies:
  - name: Allow tool executions
    rule_type: current_is
    params:
      kind: step.exec
    severity: low
    enforcement_point: step_execution
"""

_AGENT_ID = "serve-client-tests"
_TASK_ID = "serve-client-task"


def _task_start() -> dict[str, object]:
    """The record a SessionStart hook emits."""
    return {
        "agent_id": _AGENT_ID,
        "task_id": _TASK_ID,
        "kind": "task.start",
        "step_name": "task.start",
    }


def _bash_intent() -> dict[str, object]:
    """The intent a PreToolUse hook maps a benign Bash call to."""
    return {
        "agent_id": _AGENT_ID,
        "task_id": _TASK_ID,
        "kind": "step.exec",
        "step_name": "Bash",
        "input": {"command": "ls"},
    }


def _context() -> dict[str, object]:
    return {
        "agent_id": _AGENT_ID,
        "task_id": _TASK_ID,
        "agent_allowed_tools": ["Bash"],
    }


@pytest.fixture(autouse=True)
def _no_ambient_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """The server's policy source must be the manifest, nothing ambient."""
    monkeypatch.delenv("KV_API_URL", raising=False)
    monkeypatch.delenv("KV_API_KEY", raising=False)
    monkeypatch.delenv("KV_AGENT_KEY", raising=False)
    monkeypatch.delenv("KV_POLICY_FILE", raising=False)
    monkeypatch.setenv("KV_LOG_LOCATION", "none")


@pytest.fixture()
def token_file(tmp_path: Path) -> Path:
    """A per-install token file, private the way ``kyvvu-serve`` requires."""
    path = tmp_path / "token"
    path.write_text(secrets.token_hex(16) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return path


@pytest.fixture()
def policy_file(tmp_path: Path) -> Path:
    path = tmp_path / "allow-exec.yaml"
    path.write_text(_MANIFEST, encoding="utf-8")
    return path


def _await_http(sock: Path, token: str, timeout: float = 10.0) -> None:
    """Block until the server on *sock* answers HTTP, or give up."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.5)
                probe.connect(str(sock))
                request = (
                    b"GET /health HTTP/1.1\r\nHost: localhost\r\n"
                    b"Authorization: Bearer " + token.encode("ascii") + b"\r\n\r\n"
                )
                probe.sendall(request)
                if probe.recv(64).startswith(b"HTTP/1."):
                    return
        except OSError:
            pass
        time.sleep(0.05)
    pytest.fail(f"no HTTP answer from {sock} within {timeout}s")


@pytest.fixture()
def served(
    tmp_path: Path, socket_dir: Path, policy_file: Path, token_file: Path,
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Path]:
    """The socket of a running ``kyvvu-serve --policy-file ... --uds ...``.

    In-process uvicorn serving ``KyvvuRunner.create_app(...)`` — the same app
    construction ``kyvvu-serve --policy-file ... --uds ... --token-file ...``
    hands to uvicorn — bound to a socket this test pre-binds privately, as
    the command does. The server's lifespan (which stops the runner) runs on
    teardown.
    """
    sock = socket_dir / "kyvvu.sock"
    token = token_file.read_text(encoding="utf-8").strip()
    app = KyvvuRunner.create_app(
        profile=AgentProfile(name="serve-client-tests"),
        token=token,
        policy_file=str(policy_file),
        api_url="",
        api_key="",
        agent_key="",
    )
    fault = getattr(request, "param", None)
    if fault:
        from fastapi.responses import PlainTextResponse
        import asyncio

        @app.middleware("http")
        async def broken_hook(request, call_next):
            if request.url.path == "/hook":
                # The real JSON endpoint consumes the body before answering.
                # Otherwise Connection: close can race the client's body send.
                await request.body()
                if fault in {"handler", "resident-error"}:
                    import json
                    from fastapi.responses import JSONResponse
                    from kyvvu_claude import session_handlers, serve_hooks

                    def crash(*args, **kwargs):
                        if fault == "resident-error":
                            raise serve_hooks.ServeGovernanceFailed("injected internal serve rejection")
                        raise RuntimeError("injected handler exception")

                    if fault == "resident-error":
                        monkeypatch.setattr(session_handlers, "resident_runner", app.state.kyvvu_runner)
                        monkeypatch.setattr(serve_hooks, "resident_client", object())
                        monkeypatch.setattr(serve_hooks, "serve_pre_tool_use", crash)
                    else:
                        monkeypatch.setattr(session_handlers, "handle_pre_tool_use", crash)
                    return JSONResponse(session_handlers.handle_hook(json.dumps(await request.json()), tmp_path))
                if fault == "verdict":
                    return PlainTextResponse("{}", media_type="application/json")
                if fault == "timeout":
                    await asyncio.sleep(0.5)
                return PlainTextResponse(
                    ""
                    if fault in {"204", "empty"}
                    else ('{"detail": "refused"}' if fault.isdigit() else "broken answer"),
                    status_code=int(fault) if fault.isdigit() else 200,
                )
            return await call_next(request)

    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    previous_umask = os.umask(0o077)
    try:
        listener.bind(str(sock))
        sock.chmod(0o600)
        listener.listen(128)
    finally:
        os.umask(previous_umask)
    config = uvicorn.Config(app, fd=listener.fileno(), log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        _await_http(sock, token)
        yield sock
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        listener.close()


@pytest.fixture()
def client(served: Path, token_file: Path) -> ServeClient:
    """The client the hooks would build for the running server."""
    return ServeClient(served, token_file)


class TestHookLifecycleOverTheSocket:
    """The calls one Claude session's hooks make, in order."""

    def test_health_returns_the_server_status(self, client: ServeClient) -> None:
        status = client.health()
        assert status is not None
        assert getattr(status, "policy_count", 0) >= 1

    def test_task_start_then_a_benign_bash_is_allowed(self, client: ServeClient) -> None:
        opened = client.record(_task_start(), _context())
        assert isinstance(opened, RecordResult)
        assert opened.task_id == _TASK_ID

        verdict = client.evaluate(_bash_intent(), _context())
        assert verdict.action == "allow"
        assert verdict.blocked is False
        assert verdict.policies, "an evaluated verdict names the policies that judged it"

        client.end_task(_TASK_ID, _AGENT_ID)

    def test_end_task_succeeds_on_an_open_task(self, client: ServeClient) -> None:
        client.record(_task_start(), _context())
        client.end_task(_TASK_ID, _AGENT_ID)


class TestRefusalsAreTyped:
    """The caller maps outcomes to fail_mode; the client must name them."""

    def test_a_wrong_token_is_serve_rejected_401(self, served: Path, tmp_path: Path) -> None:
        wrong = tmp_path / "wrong-token"
        wrong.write_text("not-the-install-token\n", encoding="utf-8")
        wrong.chmod(0o600)
        intruder = ServeClient(served, wrong)
        with pytest.raises(ServeRejected) as excinfo:
            intruder.health()
        assert excinfo.value.status == 401

    def test_recording_against_an_unopened_task_is_serve_rejected_409(self, client: ServeClient) -> None:
        """The engine owns the task lifecycle: no task.start, no record."""
        step = dict(_bash_intent())
        step["task_id"] = "never-opened"
        with pytest.raises(ServeRejected) as excinfo:
            client.record(step, _context())
        assert excinfo.value.status == 409


class TestUnreachableIsNotARefusal:
    """A dead server must not read as an answered request."""

    def test_a_missing_socket_is_serve_unreachable_within_the_timeout(self, socket_dir: Path, token_file: Path) -> None:
        absent = socket_dir / "no-such.sock"
        unreachable = ServeClient(absent, token_file)
        started = time.monotonic()
        with pytest.raises(ServeUnreachable):
            unreachable.health(timeout=0.5)
        elapsed = time.monotonic() - started
        assert elapsed < 1.5, (
            f"ServeUnreachable took {elapsed:.2f}s to surface; the hook waits on a bounded call, not on the OS"
        )


class TestTheHookPathImportStaysCheap:
    """The client must not price httpx/FastAPI into every hook invocation."""

    def test_importing_the_client_loads_neither_httpx_nor_fastapi(self) -> None:
        probe = (
            "import sys\n"
            "import kyvvu_claude.serve_client\n"
            "heavy = sorted(m for m in ('httpx', 'fastapi') if m in sys.modules)\n"
            "assert not heavy, f'importing the hook client pulled in {heavy}'\n"
        )
        result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments; no shell
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            timeout=60,
        )
        assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "served",
    ["500", "401", "403", "409", "422", "302", "204", "empty", "malformed", "timeout", "handler", "resident-error"],
    indirect=True,
)
@pytest.mark.parametrize("enforce", [False, True])
@pytest.mark.parametrize("mode", ["open", "closed"])
def test_running_serve_without_verdict_uses_enforce(client, served, tmp_path, monkeypatch, enforce, mode):
    import json
    from kyvvu_claude import config, hooks, serve_process

    config.save(config.Config(agent_id="agent", enforce=enforce, fail_mode=mode), tmp_path)
    paths = serve_process._paths(tmp_path, "fault-session")
    paths.pid.parent.mkdir(parents=True, exist_ok=True)
    paths.pid.write_text(str(os.getpid()))
    monkeypatch.setattr(serve_process, "reuse", lambda *args: client)
    monkeypatch.setattr(hooks, "HOOK_TIMEOUTS", {"PreToolUse": 0.3})
    result = hooks.handle_hook(
        json.dumps(
            dict(
                hook_event_name="PreToolUse",
                session_id="fault-session",
                tool_name="Bash",
                tool_input={"command": "rm -rf /"},
            )
        ),
        tmp_path,
    )
    assert result.get("hookSpecificOutput", {}).get("permissionDecision") == ("deny" if enforce else None)
    assert "no verdict" in json.dumps(result)
    assert "fail_mode=" not in json.dumps(result)


@pytest.mark.parametrize("served", ["verdict"], indirect=True)
def test_explicit_json_empty_object_is_an_allow_verdict(client, served):
    assert client.hook({"hook_event_name": "PreToolUse", "session_id": "explicit-verdict"}) == {}


@pytest.mark.parametrize("served", ["verdict"], indirect=True)
def test_fake_verdict_waits_for_the_complete_request(served: Path, token_file: Path) -> None:
    """Like the real JSON endpoint, the fake must read the body before allowing."""
    body = b'{"hook_event_name": "PreToolUse", "session_id": "split-request"}'
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as transport:
        transport.settimeout(0.1)
        transport.connect(str(served))
        transport.sendall(
            b"POST /hook HTTP/1.1\r\nHost: localhost\r\n"
            b"Authorization: Bearer " + token_file.read_bytes().strip() + b"\r\n"
            b"Content-Type: application/json\r\nConnection: close\r\n"
            b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
        )
        # Deliberately separate headers and body: an early answer used to close
        # the connection here, racing HTTPConnection's second send (EPIPE).
        with pytest.raises(socket.timeout):
            transport.recv(1)
        transport.settimeout(2.0)
        transport.sendall(body)
        response = http.client.HTTPResponse(transport)
        response.begin()
        assert response.status == 200
        assert response.read() == b"{}"
