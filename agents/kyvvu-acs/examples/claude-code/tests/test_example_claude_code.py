# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Pipe captured Claude Code hook inputs through acs_shim.py against a Guardian.

Starts a real ``kyvvu acs serve`` (with ``--ask``), then runs the shim as a
subprocess feeding it captured ``PreToolUse`` events on stdin — exactly as
Claude Code would — and asserts the ``permissionDecision`` for deny, allow and
ask.
"""

from __future__ import annotations

import http.client
import json
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx
import pytest

_HERE = Path(__file__).resolve().parent
_SHIM = _HERE.parent / "acs_shim.py"
_MANIFEST = _HERE.parents[2] / "kyvvu_acs" / "manifests" / "acs-guardian.yaml"
# The file-write gate that gives Claude Code its `ask` case (acs-guardian.yaml
# gates step.credential, which no Claude Code tool maps to).
_WRITE_GATE = _HERE.parent / "policies.yaml"
# Claude Code session ids are UUIDs, and the ACS envelope requires one.
_SESSION = "7d2e4f61-9a3b-4c8d-b5e0-1f6a2c9d3e47"
_WRITE_SESSION = "3a9c1e57-2b4d-4f86-8e1a-6c0d7b5f9e23"
_SETTLE_SESSION = "c84b2d16-5e7f-4a93-b2c1-9d0e3f6a8b54"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_health(url: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if httpx.get(url, timeout=1.0).status_code == 200:
                return
        except httpx.HTTPError:
            time.sleep(0.2)
    raise AssertionError(f"Guardian did not become healthy at {url}")


@pytest.fixture(scope="module")
def guardian_url() -> Any:
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 — fixed argv
        [sys.executable, "-m", "kyvvu_acs", "serve",
         "--policy-file", str(_MANIFEST), "--policy-file", str(_WRITE_GATE),
         "--port", str(port), "--allow-unsigned", "--ask"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    try:
        _wait_health(f"http://127.0.0.1:{port}/health")
        yield f"http://127.0.0.1:{port}/acs"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()


def _run_shim(event: dict[str, Any], guardian_url: str) -> dict[str, Any]:
    import os

    env = {**os.environ, "ACS_GUARDIAN_URL": guardian_url}
    proc = subprocess.run(  # noqa: S603 — fixed argv
        [sys.executable, str(_SHIM)],
        input=json.dumps(event), capture_output=True, text=True, env=env,
    )
    assert proc.returncode == 0, proc.stderr
    return json.loads(proc.stdout or "{}")


def _tool_use_id() -> str:
    """A fresh Claude Code tool_use_id, one per tool invocation."""
    return f"toolu_{uuid.uuid4().hex}"


def _pre(tool_name: str, tool_input: dict[str, Any], session: str = _SESSION,
         tool_use_id: str | None = None) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": session,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_use_id": tool_use_id or _tool_use_id(),
    }


def _decision(out: dict[str, Any]) -> str:
    hso = out.get("hookSpecificOutput")
    return hso["permissionDecision"] if hso else "allow"


def test_destructive_command_is_denied(guardian_url: str) -> None:
    out = _run_shim(_pre("Bash", {"command": "rm -rf /"}), guardian_url)
    assert _decision(out) == "deny"


def test_benign_command_is_allowed(guardian_url: str) -> None:
    out = _run_shim(_pre("Bash", {"command": "ls -la"}), guardian_url)
    assert _decision(out) == "allow"


def test_credential_read_is_asked(guardian_url: str) -> None:
    """A credential read maps to step.credential, which the manifest gates -> ask."""
    out = _run_shim(_pre("vault_get", {"key": "db", "capability": "credential.read"}), guardian_url)
    assert _decision(out) == "ask"


def _post(tool_name: str, tool_input: dict[str, Any], tool_response: Any, *,
          tool_use_id: str, session: str = _SESSION) -> dict[str, Any]:
    return {
        "hook_event_name": "PostToolUse",
        "session_id": session,
        "tool_name": tool_name,
        "tool_input": tool_input,
        "tool_response": tool_response,
        "tool_use_id": tool_use_id,
    }


def test_file_write_is_asked(guardian_url: str) -> None:
    """A Write maps to step.resource POST, which policies.yaml gates -> ask.

    This is the documented `ask` case for Claude Code: `vault_get` is not a tool
    Claude Code emits, but `Write` is, and it maps to the step.resource POST the
    file-write gate requires a human approval for.
    """
    write = _pre("Write", {"file_path": "/proj/notes.txt", "content": "hi"}, session=_WRITE_SESSION)
    out = _run_shim(write, guardian_url)
    assert _decision(out) == "ask"


def test_file_write_gate_settles_on_post_tool_use(guardian_url: str) -> None:
    """The approved write's PostToolUse settles the gate (shim returns allow, {})."""
    write_input = {"file_path": "/proj/settled.txt", "content": "hi"}
    tool_use_id = _tool_use_id()
    pre = _run_shim(_pre("Write", write_input, session=_SETTLE_SESSION, tool_use_id=tool_use_id),
                    guardian_url)
    assert _decision(pre) == "ask"
    # Claude Code runs the approved write, then fires PostToolUse; the shim sends
    # the toolCallResult that settles the gate and returns an empty (allow) body.
    post = _run_shim(_post("Write", write_input, {"ok": True}, tool_use_id=tool_use_id,
                           session=_SETTLE_SESSION), guardian_url)
    assert post == {}


def test_guardian_unreachable_fails_closed() -> None:
    out = _run_shim(_pre("Bash", {"command": "ls"}), "http://127.0.0.1:1/acs")
    assert _decision(out) == "deny"


class _Exchange:
    """One envelope the shim sent and the Guardian's JSON-RPC answer to it."""

    def __init__(self, request: dict[str, Any], response: dict[str, Any]) -> None:
        self.request = request
        self.response = response


@pytest.fixture
def recorded(guardian_url: str) -> Iterator[tuple[str, list[_Exchange]]]:
    """A pass-through proxy in front of the real Guardian that records each exchange.

    The shim runs as a separate process, so what it put on the wire is observed
    here, between it and the Guardian, rather than by importing it.
    """
    exchanges: list[_Exchange] = []
    target = urllib.parse.urlsplit(guardian_url)

    class _Forward(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            upstream = http.client.HTTPConnection(target.netloc, timeout=10)
            try:
                upstream.request("POST", target.path, body=body,
                                 headers={"Content-Type": "application/json"})
                reply = upstream.getresponse().read()
            finally:
                upstream.close()
            exchanges.append(_Exchange(json.loads(body), json.loads(reply)))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Forward)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}/acs", exchanges
    finally:
        server.shutdown()
        server.server_close()


def test_identical_calls_with_different_tool_use_ids_are_each_decided(
    recorded: tuple[str, list[_Exchange]],
) -> None:
    """The same command twice is two invocations, not a replay of one."""
    url, exchanges = recorded
    session = str(uuid.uuid4())
    first = _run_shim(_pre("Bash", {"command": "ls -la"}, session=session), url)
    second = _run_shim(_pre("Bash", {"command": "ls -la"}, session=session), url)

    assert [_decision(first), _decision(second)] == ["allow", "allow"]
    assert [x.response.get("result", {}).get("decision") for x in exchanges] == ["allow", "allow"]
    first_id, second_id = (x.request["params"]["request_id"] for x in exchanges)
    assert first_id != second_id


def test_post_tool_use_refers_to_its_pre_tool_use_request(
    recorded: tuple[str, list[_Exchange]],
) -> None:
    """PostToolUse's request_id_ref names the request_id its PreToolUse sent."""
    url, exchanges = recorded
    session = str(uuid.uuid4())
    tool_use_id = _tool_use_id()
    command = {"command": "ls -la"}
    _run_shim(_pre("Bash", command, session=session, tool_use_id=tool_use_id), url)
    _run_shim(_post("Bash", command, {"stdout": "."}, tool_use_id=tool_use_id, session=session), url)

    pre, post = exchanges
    assert pre.request["method"] == "steps/toolCallRequest"
    assert post.request["method"] == "steps/toolCallResult"
    assert post.request["params"]["payload"]["request_id_ref"] == pre.request["params"]["request_id"]
    assert "error" not in post.response


@pytest.mark.parametrize("missing", ["session_id", "tool_use_id"])
def test_pre_tool_use_without_an_invocation_identity_is_denied_unsent(
    recorded: tuple[str, list[_Exchange]], missing: str,
) -> None:
    """Without a session_id and tool_use_id no hook can name this invocation; refuse."""
    url, exchanges = recorded
    event = _pre("Bash", {"command": "ls -la"}, session=str(uuid.uuid4()))
    del event[missing]
    out = _run_shim(event, url)

    assert _decision(out) == "deny"
    assert missing in out["hookSpecificOutput"]["permissionDecisionReason"]
    assert exchanges == []
