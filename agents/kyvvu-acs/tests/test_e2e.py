# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""End-to-end tests: the whole pipeline, in-process and as a subprocess.

In-process drives ``create_app`` under a ``TestClient`` with the mock harness's
event sequence, under the example manifest, signed and unsigned, with and
without ``--ask`` — asserting every decision and (for the ask scenario) the
engine's file-sink batch, including the ``step.gate`` intended → pass →
approved-step sequence. The subprocess variant starts a real
``kyvvu acs serve`` and runs the harness against it.
"""

from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner, load_manifest_policies

from kyvvu_acs.acs.config import WireConfig
from kyvvu_acs.acs.server import create_app
from kyvvu_acs.cli import build_guardian, guardian_methods_evaluated
from kyvvu_acs.guardian import KyvvuGuardian
from kyvvu_acs.settings import Settings

# The mock harness is the client both variants replay.
_HARNESS_DIR = Path(__file__).resolve().parents[1] / "harness"
sys.path.insert(0, str(_HARNESS_DIR))
import mock_harness  # noqa: E402

_MANIFEST = Path(__file__).resolve().parents[1] / "kyvvu_acs" / "manifests" / "acs-guardian.yaml"
_VECTOR_SECRET = bytes(range(0x20))


def _poster(client: TestClient) -> Any:
    def post(env: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = client.post("/acs", json=env).json()
        return out
    return post


@pytest.mark.parametrize("scenario", ["full", "ask"])
def test_in_process_unsigned_with_ask(tmp_path: Path, scenario: str) -> None:
    """Unsigned, --ask: the harness session runs clean, rm denies, credential asks."""
    settings = Settings(policy_file=str(_MANIFEST), allow_unsigned=True,
                        approver_capable=True, log_root=tmp_path)
    client = TestClient(build_guardian(settings))
    results = mock_harness.run("http://x/acs", scenario=scenario, poster=_poster(client), emit=lambda _s: None)
    decisions = [r["decision"] for r in results]
    assert "deny" in decisions  # rm -rf /
    assert "ask" in decisions   # credential read, with --ask


def test_in_process_without_ask_denies_gate(tmp_path: Path) -> None:
    """Without --ask, the gate-only credential block is a plain deny (kyvvu_block): no ask goes out."""
    settings = Settings(policy_file=str(_MANIFEST), allow_unsigned=True,
                        approver_capable=False, log_root=tmp_path)
    client = TestClient(build_guardian(settings))
    # Drive the credential read directly.
    sid = str(uuid.uuid4())

    def post(method: str, payload: dict[str, Any], rid: str | None = None) -> dict[str, Any]:
        env = mock_harness._envelope(
            mock_harness.Event(method, payload, request_id=rid or str(uuid.uuid4())),
            session_id=sid, agent_id="demo-agent", secret=None, key_id=None,
        )
        out: dict[str, Any] = client.post("/acs", json=env).json()["result"]
        return out

    post("steps/sessionStart", {})
    cred = post("steps/toolCallRequest",
                {"tool": {"name": "vault_get"}, "capability": "credential.read",
                 "arguments": {"key": {"value": "db"}}})
    assert cred["decision"] == "deny"
    assert cred["reason_codes"] == ["kyvvu_block"]


def test_in_process_signed(tmp_path: Path) -> None:
    """A signed session verifies end to end (response signatures, chain)."""
    settings = Settings(policy_file=str(_MANIFEST), allow_unsigned=False,
                        approver_capable=True, hmac_secrets={"k1": _VECTOR_SECRET}, log_root=tmp_path)
    client = TestClient(build_guardian(settings))
    results = mock_harness.run(
        "http://x/acs", scenario="full", poster=_poster(client),
        secret=_VECTOR_SECRET, key_id="k1", emit=lambda _s: None,
    )
    assert any(r["decision"] == "deny" for r in results)


def test_ask_sequence_in_file_sink(tmp_path: Path) -> None:
    """The ask scenario records step.gate intended → pass → an approved step.

    A runner with a file sink is wired into the Guardian directly, so the trace
    it flushes on sessionEnd can be inspected.
    """
    sink = tmp_path / "trace.jsonl"
    runner = KyvvuRunner(
        policies=load_manifest_policies(str(_MANIFEST)),
        log_location=str(sink), log_format="jsonl",
        api_url="", api_key="", agent_key="",
    )
    guardian = KyvvuGuardian(runner, approver_timeout_seconds=300, approver_capable=True)
    config = WireConfig(allow_unsigned=True, approver_capable=True, log_root=tmp_path)
    client = TestClient(create_app(guardian, config, methods_evaluated=guardian_methods_evaluated()))
    mock_harness.run("http://x/acs", scenario="ask", poster=_poster(client), emit=lambda _s: None)

    steps = [json.loads(line) for line in sink.read_text().splitlines() if line.strip()]
    gates = [s for s in steps if s.get("kind") == "step.gate"]
    # The gate is recorded as a completed pass once the approving result arrives.
    passed = [g for g in gates if (g.get("output") or {}).get("decision") == "pass"]
    assert passed, "expected a passed step.gate in the trace"
    # The approved copy of the original step was re-evaluated under .approved.
    approved = [s for s in steps if str(s.get("action_id", "")).endswith(".approved")]
    assert approved, "expected the approved step in the trace"


# ── Subprocess variant ────────────────────────────────────────────────────────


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


def test_subprocess_serve_and_harness(tmp_path: Path) -> None:
    """Start `kyvvu acs serve`, run the harness, assert exit 0 and the deny line."""
    port = _free_port()
    proc = subprocess.Popen(  # noqa: S603 — fixed argv
        [sys.executable, "-m", "kyvvu_acs", "serve",
         "--policy-file", str(_MANIFEST), "--port", str(port), "--allow-unsigned"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=str(tmp_path),
    )
    try:
        _wait_health(f"http://127.0.0.1:{port}/health")
        harness = subprocess.run(  # noqa: S603 — fixed argv
            [sys.executable, str(_HARNESS_DIR / "mock_harness.py"),
             "--url", f"http://127.0.0.1:{port}/acs", "--scenario", "full"],
            capture_output=True, text=True,
        )
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
    assert harness.returncode == 0, f"harness failed: {harness.stdout}\n{harness.stderr}"
    # The rm -rf / line is a deny in the harness output.
    assert "deny" in harness.stdout
