# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Guardian lifecycle and decisions through real ACS JSON-RPC hooks."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.cli import build_guardian
from kyvvu_acs.settings import Settings
from tests.conftest import VALID_PAYLOADS
from tests._support import (
    ACS_GUARDIAN_MANIFEST,
    assert_valid_response,
    guardian_on_manifest,
    make_request,
    platform_guardian,
    post,
    read_trace,
)


def _guardian(log_root: Path, *, approver_timeout_seconds: int = 300) -> TestClient:
    return TestClient(build_guardian(Settings(
        policy_file=str(ACS_GUARDIAN_MANIFEST), allow_unsigned=True, log_root=log_root,
        approver_capable=True, approver_timeout_seconds=approver_timeout_seconds,
    )))


def _hook(method: str, payload: dict[str, Any], *, session: str, request_id: str | None = None) -> dict[str, Any]:
    return make_request(method, payload, session_id=session, request_id=request_id, agent_id="demo-agent")


def _decide(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    body = post(client, envelope)
    assert_valid_response(body)
    assert "result" in body, body
    result: dict[str, Any] = body["result"]
    assert not {"guardian_error", "envelope_invalid"}.intersection(result.get("reason_codes", [])), result
    return result


@pytest.fixture
def session() -> str:
    return str(uuid.uuid4())


# ── Agent identity: pinned (platform) vs bound (local) ─────────────────────────


def test_pinned_guardian_logs_under_its_agent_ignoring_the_envelope(
    tmp_path: Path, session: str
) -> None:
    """Platform mode pins to the registered agent; a harness's agent_id is advisory.

    The envelope names ``demo-agent``, but the Guardian is pinned to
    ``platform-agent-id`` — the hook is accepted (never refused) and the whole
    trace records under the pinned agent, so logs land under the right name.
    """
    sink = tmp_path / "trace.jsonl"
    guardian = platform_guardian(sink, tmp_path / "logs", registered_agent_id="platform-agent-id")
    assert _decide(guardian, _hook("steps/sessionStart", {}, session=session))["decision"] == "allow"
    assert _decide(guardian,
        _hook("steps/userMessage", {"content": [{"type": "text", "value": "hi"}]}, session=session)
    )["decision"] == "allow"
    assert _decide(guardian,
        _hook("steps/sessionEnd", {"reason": "completed"}, session=session)
    )["decision"] == "allow"

    trace = read_trace(sink)
    assert {step["agent_id"] for step in trace} == {"platform-agent-id"}
    assert {step["properties"]["acs"]["agent_id"] for step in trace} == {"demo-agent"}


def test_close_flushes_an_unended_session(tmp_path: Path, session: str) -> None:
    """Stopping the Guardian ships an open session's trace — no ``sessionEnd`` needed.

    A session that is interrupted (the harness aborts, the client disconnects)
    must not vanish from the audit trail. ``close()`` ends the open task and
    flushes, so the recorded steps reach the sink.
    """
    sink = tmp_path / "trace.jsonl"
    guardian = platform_guardian(sink, tmp_path / "logs", registered_agent_id="platform-agent-id")
    with guardian:
        assert _decide(guardian, _hook("steps/sessionStart", {}, session=session))["decision"] == "allow"
        assert _decide(guardian,
            _hook("steps/userMessage", {"content": [{"type": "text", "value": "hi"}]}, session=session)
        )["decision"] == "allow"
        # No sessionEnd: stop the Guardian instead.
    trace = sink.read_text()
    assert "task.start" in trace
    assert "platform-agent-id" in trace
    # The session is closed on shutdown, not left perpetually running.
    assert "task.end" in trace


def test_ignored_methods_record_no_aag_step(tmp_path: Path, session: str) -> None:
    """turnStart/turnEnd/preCompact/postCompact are allowed but never recorded.

    They carry no AAG step (mapping doc §5.4): the wire layer chains a
    ContextEntry, but the engine sees nothing — not even a step.unknown.
    """
    sink = tmp_path / "trace.jsonl"
    guardian = platform_guardian(sink, tmp_path / "logs", registered_agent_id="a")
    with guardian:
        _decide(guardian, _hook("steps/sessionStart", {}, session=session))
        for method in ("turnStart", "turnEnd", "preCompact", "postCompact"):
            result = _decide(guardian, _hook(
                f"steps/{method}", VALID_PAYLOADS[f"steps/{method}"], session=session,
            ))
            assert result["decision"] == "allow"
        _decide(guardian,
            _hook("steps/userMessage", {"content": [{"type": "text", "value": "hi"}]}, session=session)
        )

    trace = sink.read_text()
    assert "task.start" in trace and "userMessage" in trace  # the real steps are there
    assert "step.unknown" not in trace
    for method in ("turnStart", "turnEnd", "preCompact", "postCompact"):
        assert method not in trace, f"{method} must not be recorded as an AAG step"


def test_unpinned_guardian_refuses_a_foreign_agent(session: str, tmp_path: Path) -> None:
    """Local mode binds to one agent and refuses a later different one."""
    guardian = guardian_on_manifest(tmp_path, agent_id="bound-agent")
    body = post(guardian, _hook("steps/sessionStart", {}, session=session))
    assert_valid_response(body)
    assert body["error"]["code"] == -32000


# ── The decision table ────────────────────────────────────────────────────────


def test_benign_command_allows(session: str, tmp_path: Path) -> None:
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/toolCallRequest",
                       {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "ls -la"}},
                        "raw_command": "ls -la", "capability": "process.execute"}, session=session))
    assert d["decision"] == "allow"


@pytest.mark.parametrize("payload", [
    {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "rm -rf /"}}},
    {"tool": {"name": "run"}, "capability": "process.execute", "arguments": {"cmd": {"value": "rm -rf /"}}},
])
def test_destructive_command_denies(session: str, tmp_path: Path, payload: dict[str, Any]) -> None:
    """Both rm -rf / payloads from the ACS mapping contract §2 are denied."""
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/toolCallRequest", payload, session=session))
    assert d["decision"] == "deny"
    assert d["reason_codes"] == ["kyvvu_block"]


def test_egress_off_allowlist_denies(session: str, tmp_path: Path) -> None:
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/toolCallRequest",
                       {"tool": {"name": "post"}, "capability": "network.egress",
                        "arguments": {"url": {"value": "https://evil.test/x"}}}, session=session))
    assert d["decision"] == "deny"


def test_egress_on_allowlist_allows(session: str, tmp_path: Path) -> None:
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/toolCallRequest",
                       {"tool": {"name": "post"}, "capability": "network.egress",
                        "arguments": {"url": {"value": "https://docs.anthropic.com/x"}}}, session=session))
    assert d["decision"] == "allow"


# ── ask → step.gate ───────────────────────────────────────────────────────────


def test_credential_read_is_ask(session: str, tmp_path: Path) -> None:
    """A credential read (gate-only block) is answered ask with ask_details."""
    g = _guardian(tmp_path, approver_timeout_seconds=120)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/toolCallRequest",
                       {"tool": {"name": "vault_get"}, "capability": "credential.read",
                        "arguments": {"key": {"value": "db"}}}, session=session))
    assert d["decision"] == "ask"
    assert d["reason_codes"] == ["kyvvu_gate_required"]
    assert d["ask_details"] is not None
    assert d["ask_details"]["approver"] == {"type": "human", "id": "harness"}
    assert d["ask_details"]["timeout_seconds"] == 120
    assert d["ask_details"]["timeout_disposition"] == "deny"


def test_approving_result_settles_the_gate(session: str, tmp_path: Path) -> None:
    """The toolCallResult for an asked request settles the gate and allows."""
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    rid = str(uuid.uuid4())
    ask = _decide(g, _hook("steps/toolCallRequest",
                         {"tool": {"name": "vault_get"}, "capability": "credential.read",
                          "arguments": {"key": {"value": "db"}}}, session=session, request_id=rid))
    assert ask["decision"] == "ask"
    result = _decide(g, _hook("steps/toolCallResult",
                            {"tool": {"name": "vault_get"}, "exit_status": "success",
                             "outputs": [{"value": "secret"}], "request_id_ref": rid}, session=session))
    assert result["decision"] == "allow"


# ── Session / subagent lifecycle ──────────────────────────────────────────────


def test_subagent_opens_and_closes_its_own_task(session: str, tmp_path: Path) -> None:
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    sub = str(uuid.uuid4())
    opened = _decide(g, _hook("steps/subagentStart",
                            {"subagent_session_id": sub, "parent_session_id": session,
                             "parent_step_id": "s1", "intent_derivation": "inherit_full"}, session=session))
    assert opened["decision"] == "allow"
    closed = _decide(g, _hook("steps/subagentStop",
                            {"subagent_session_id": sub, "outcome": "completed"}, session=session))
    assert closed["decision"] == "allow"


def test_non_message_trigger_reopen_is_idempotent(session: str, tmp_path: Path) -> None:
    """A non-message agentTrigger after the task is open does not raise (the old bug)."""
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    d = _decide(g, _hook("steps/agentTrigger", {"trigger_type": "scheduled"}, session=session))
    assert d["decision"] == "allow"
    # A second one is still a no-op, not a TaskStateError.
    d2 = _decide(g, _hook("steps/agentTrigger", {"trigger_type": "system"}, session=session))
    assert d2["decision"] == "allow"


def test_hook_before_session_start_opens_task(session: str, tmp_path: Path) -> None:
    """A hook arriving before sessionStart opens the task (ACS §8)."""
    g = _guardian(tmp_path)
    d = _decide(g, _hook("steps/toolCallRequest",
                       {"tool": {"name": "Read"}, "capability": "filesystem.read",
                        "arguments": {"path": {"value": "README.md"}}}, session=session))
    assert d["decision"] == "allow"


# ── One Guardian, one agent ───────────────────────────────────────────────────


def test_foreign_agent_is_refused(session: str, tmp_path: Path) -> None:
    g = _guardian(tmp_path)
    _decide(g, _hook("steps/sessionStart", {}, session=session))
    foreign = make_request("steps/sessionStart", {}, session_id=str(uuid.uuid4()), agent_id="other-agent")
    body = post(g, foreign)
    assert_valid_response(body)
    assert body["error"]["code"] == -32000
