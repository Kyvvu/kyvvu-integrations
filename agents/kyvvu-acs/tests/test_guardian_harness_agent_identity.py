# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The agent id a harness declares, and the time it declares, as the trace records them.

In platform mode the Guardian is pinned to the Kyvvu agent it registered. The
``metadata.agent_id`` a harness sends is advisory: it never becomes the Kyvvu
``agent_id`` (so its format does not matter), and it is recorded on every
step as ``properties.acs.agent_id`` so two harnesses sharing one
Guardian can be told apart. In local mode the first envelope binds the agent,
so an empty or malformed id is refused with ``SESSION_REFUSED`` (-32000) before
it can bind, and a well-formed agent can still bind afterwards.

A recorded step carries the envelope's ``timestamp``, not the time the Guardian
happened to record it.

Every test drives real ACS JSON-RPC hooks through the wire app.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner

from tests._support import (
    ACS_GUARDIAN_MANIFEST,
    GuardianHooks,
    assert_valid_response,
    guardian_on_manifest,
    make_request,
    platform_guardian,
    read_trace,
    tool_call_request,
    tool_call_result,
    user_message,
)

# The id a platform returns on registration: a UUID no harness knows.
_REGISTERED = "0b9e6f0c-5d1a-4c55-9a3e-2f7d8c1b4a60"
_SESSION_REFUSED = -32000


def _post(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/acs", json=envelope)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert_valid_response(body)
    return body


def _decided(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    """POST a hook that must reach a real decision, not a protocol error or a fail-open."""
    body = _post(client, envelope)
    assert "result" in body, body
    result: dict[str, Any] = body["result"]
    assert "guardian_error" not in result.get("reason_codes", []), result
    return result


def _run_session(client: TestClient, *, declared: str, text: str) -> str:
    """Drive one full session as a harness declaring *declared*; return its session id."""
    session = str(uuid.uuid4())

    def hook(method: str, payload: dict[str, Any], *, request_id: str | None = None) -> dict[str, Any]:
        return _decided(client, make_request(
            method, payload, session_id=session, agent_id=declared, request_id=request_id,
        ))

    assert hook("steps/sessionStart", {})["decision"] == "allow"
    assert hook("steps/userMessage", user_message(text))["decision"] == "allow"
    request_id = str(uuid.uuid4())
    assert hook("steps/toolCallRequest", tool_call_request("ls -la"), request_id=request_id)["decision"] == "allow"
    assert hook("steps/toolCallResult", tool_call_result("ls -la", request_id_ref=request_id))["decision"] == "allow"
    assert hook("steps/sessionEnd", {"reason": "completed"})["decision"] == "allow"
    return session


def _steps(trace: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recorded steps, including task boundaries and excluding violation reports."""
    return [step for step in trace if "seq" in step]


def _declared_on(step: dict[str, Any]) -> Any:
    """The harness-declared agent id a step records, or ``None``."""
    return ((step.get("properties") or {}).get("acs") or {}).get("agent_id")


def _at(when: str) -> datetime:
    return datetime.fromisoformat(when.replace("Z", "+00:00"))


# ── Platform mode: the declared id is advisory, and recorded ────────────────────


def test_two_harnesses_on_one_platform_guardian_are_told_apart_in_the_trace(tmp_path: Path) -> None:
    """Two sessions declaring different ids record under the registered agent, each with its own id."""
    trace_path = tmp_path / "trace.jsonl"
    client = platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED)

    with patch.object(KyvvuRunner, "evaluate", autospec=True, side_effect=KyvvuRunner.evaluate) as evaluate:
        claude = _run_session(client, declared="claude-code", text="hello from the first harness")
        opencode = _run_session(client, declared="opencode", text="hello from the second harness")

    evaluated = [call.args[1] for call in evaluate.call_args_list]
    assert {step.kind.value for step in evaluated} == {"task.start", "step.message", "step.resource"}
    for step in evaluated:
        assert step.agent_id == _REGISTERED
        assert step.properties["acs"]["agent_id"] == ("claude-code" if step.task_id == claude else "opencode")

    trace = read_trace(trace_path)
    assert trace, "nothing was recorded"

    for session, text in (
        (claude, "hello from the first harness"),
        (opencode, "hello from the second harness"),
    ):
        steps = [step for step in _steps(trace) if step["task_id"] == session]
        assert [step["kind"] for step in steps] == ["task.start", "step.message", "step.resource", "task.end"]
        messages = [step for step in steps if step["kind"] == "step.message"]
        completed_tools = [step for step in steps if step.get("input") == tool_call_request("ls -la")]
        assert len(messages) == 1, steps
        assert messages[0]["input"] == user_message(text)
        assert len(completed_tools) == 1, steps
        assert completed_tools[0]["kind"] == "step.resource"
        assert completed_tools[0]["verb"] == "GET"
        assert completed_tools[0]["output"] == {"raw": "ok", "exit_status": "success"}

    assert {step["agent_id"] for step in trace} == {_REGISTERED}
    by_task: dict[str, set[Any]] = {}
    for step in _steps(trace):
        by_task.setdefault(step["task_id"], set()).add(_declared_on(step))
    assert by_task, "no step was recorded"
    assert by_task == {claude: {"claude-code"}, opencode: {"opencode"}}


@pytest.mark.parametrize("explicit_start", [False, True])
def test_shutdown_boundaries_retain_each_sessions_declared_identity(tmp_path: Path, explicit_start: bool) -> None:
    """Shutdown closes each unended session with its declared id and the shutdown time."""
    trace_path = tmp_path / "trace.jsonl"
    sessions = {str(uuid.uuid4()): "Claude Code", str(uuid.uuid4()): "opencode"}
    timestamp = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    with platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED) as client:
        if explicit_start:
            for session, declared in sessions.items():
                assert _decided(client, make_request(
                    "steps/sessionStart", {}, session_id=session, agent_id=declared, timestamp=timestamp,
                ))["decision"] == "allow"
        for session, declared in reversed(sessions.items()):
            assert _decided(client, make_request(
                "steps/userMessage", user_message("still open"), session_id=session,
                agent_id=declared, timestamp=timestamp,
            ))["decision"] == "allow"
        shutdown_started = datetime.now(timezone.utc)
        # No sessionEnd hooks: leaving the client shuts down the Guardian.
    shutdown_finished = datetime.now(timezone.utc)

    steps = _steps(read_trace(trace_path))
    assert {step["task_id"] for step in steps} == set(sessions)
    assert {step["agent_id"] for step in steps} == {_REGISTERED}
    for session, declared in sessions.items():
        task_steps = [step for step in steps if step["task_id"] == session]
        assert [step["kind"] for step in task_steps] == ["task.start", "step.message", "task.end"]
        assert {_declared_on(step) for step in task_steps} == {declared}
        assert shutdown_started <= _at(task_steps[-1]["timestamp"]) <= shutdown_finished


def test_a_declared_id_outside_the_kyvvu_id_grammar_is_still_governed_and_recorded(tmp_path: Path) -> None:
    """``"Claude Code"`` (a space) is no Kyvvu id; it is recorded verbatim and every hook is decided."""
    trace_path = tmp_path / "trace.jsonl"
    client = platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED)

    _run_session(client, declared="Claude Code", text="hi")
    session = str(uuid.uuid4())
    # Policy still applies: a destructive command is denied by policy, not let
    # through by a validation failure.
    blocked = _decided(client, make_request(
        "steps/toolCallRequest", tool_call_request("rm -rf /"),
        session_id=session, agent_id="Claude Code",
    ))
    assert blocked["decision"] == "deny"
    assert blocked["reason_codes"] == ["kyvvu_block"]

    trace = read_trace(trace_path)
    assert {step["agent_id"] for step in trace} == {_REGISTERED}
    steps = _steps(trace)
    assert steps, "no step was recorded"
    assert {_declared_on(step) for step in steps} == {"Claude Code"}


@pytest.mark.parametrize("first_method,first_payload", [
    ("steps/sessionStart", {}),
    ("steps/userMessage", user_message("implicit start")),
    ("steps/agentTrigger", {"trigger_type": "scheduled"}),
    ("steps/agentTrigger", {"trigger_type": "system"}),
    (None, None),
])
@pytest.mark.parametrize("reason,end_kind", [("completed", "task.end"), ("error", "task.error")])
def test_hook_derived_boundaries_retain_the_declared_identity(
    tmp_path: Path, first_method: str | None, first_payload: dict[str, Any] | None, reason: str, end_kind: str,
) -> None:
    """Explicit and implicit starts, including non-message triggers, retain the hook identity and time."""
    trace_path = tmp_path / "trace.jsonl"
    client = platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED)
    session = str(uuid.uuid4())
    timestamp = (datetime.now(timezone.utc) - timedelta(seconds=30)).isoformat()
    if first_method is not None:
        assert _decided(client, make_request(
            first_method, first_payload or {}, session_id=session, agent_id="Claude Code", timestamp=timestamp,
        ))["decision"] == "allow"
    end_timestamp = (datetime.now(timezone.utc) - timedelta(seconds=20)).isoformat()
    assert _decided(client, make_request(
        "steps/sessionEnd", {"reason": reason}, session_id=session, agent_id="Claude Code", timestamp=end_timestamp,
    ))["decision"] == "allow"

    steps = _steps(read_trace(trace_path))
    boundaries = [step for step in steps if step["kind"].startswith("task.")]
    assert [step["kind"] for step in boundaries] == ["task.start", end_kind]
    assert _at(boundaries[0]["timestamp"]) == _at(timestamp if first_method else end_timestamp)
    assert _at(boundaries[1]["timestamp"]) == _at(end_timestamp)
    assert {step["agent_id"] for step in steps} == {_REGISTERED}
    assert {_declared_on(step) for step in steps} == {"Claude Code"}


@pytest.mark.parametrize("outcome,end_kind", [("completed", "task.end"), ("failed", "task.error")])
def test_subagent_boundaries_retain_the_declared_identity(tmp_path: Path, outcome: str, end_kind: str) -> None:
    """Subagent boundaries carry the declaring harness's identity on the child's task."""
    trace_path = tmp_path / "trace.jsonl"
    client = platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED)
    parent, child = str(uuid.uuid4()), str(uuid.uuid4())
    assert _decided(client, make_request(
        "steps/subagentStart",
        {"subagent_session_id": child, "parent_session_id": parent,
         "parent_step_id": "s1", "intent_derivation": "inherit_full"},
        session_id=parent, agent_id="Claude Code",
    ))["decision"] == "allow"
    assert _decided(client, make_request(
        "steps/subagentStop", {"subagent_session_id": child, "outcome": outcome},
        session_id=parent, agent_id="Claude Code",
    ))["decision"] == "allow"

    steps = _steps(read_trace(trace_path))
    assert [step["kind"] for step in steps] == ["task.start", end_kind]
    assert steps[0]["parent_task_id"] == parent
    assert {step["task_id"] for step in steps} == {child}
    assert {step["agent_id"] for step in steps} == {_REGISTERED}
    assert {_declared_on(step) for step in steps} == {"Claude Code"}


# ── Local mode: the first envelope binds, so it must be a usable id ────────────


def test_local_guardian_records_the_declared_identity_on_every_step(tmp_path: Path) -> None:
    """Local boundaries, messages, completed tools and denied tools retain the declared identity."""
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", trace_path=tmp_path / "trace.jsonl")
    request_id, blocked_id = str(uuid.uuid4()), str(uuid.uuid4())
    with hooks.client:
        assert hooks.post("steps/sessionStart", {})["decision"] == "allow"
        assert hooks.post("steps/userMessage", user_message("hello locally"))["decision"] == "allow"
        assert hooks.post("steps/toolCallRequest", tool_call_request("ls -la"),
                          request_id=request_id)["decision"] == "allow"
        assert hooks.post("steps/toolCallResult", tool_call_result("ls -la", request_id_ref=request_id))[
            "decision"
        ] == "allow"
        denied = hooks.post("steps/toolCallRequest", tool_call_request("rm -rf /"), request_id=blocked_id)
        assert denied["decision"] == "deny"
        assert denied["reason_codes"] == ["kyvvu_block"]
        # The JSONL sink also carries violation reports; recorded steps have a sequence.
        steps = _steps(hooks.trace())

    assert len(steps) == 5, steps
    assert steps[0]["kind"] == "task.start"
    assert steps[-1]["kind"] == "task.end"
    messages = [step for step in steps if step["kind"] == "step.message"]
    assert len(messages) == 1, steps
    assert messages[0]["input"] == user_message("hello locally")
    by_action = {step.get("action_id"): step for step in steps}
    assert {request_id, blocked_id} <= by_action.keys(), steps
    assert by_action[request_id]["output"] == {"raw": "ok", "exit_status": "success"}
    assert by_action[blocked_id]["input"] == tool_call_request("rm -rf /")
    assert by_action[blocked_id]["output"]["status"] == "blocked"
    assert {step["task_id"] for step in steps} == {hooks.session_id}
    assert {step["agent_id"] for step in steps} == {"agent-1"}
    assert {_declared_on(step) for step in steps} == {"agent-1"}


def test_local_guardian_refuses_an_empty_agent_id_as_the_first_envelope(tmp_path: Path) -> None:
    """An empty ``metadata.agent_id`` cannot bind a local Guardian; a real one still can."""
    client = guardian_on_manifest(tmp_path)

    empty = _post(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="",
    ))
    assert "result" not in empty, empty
    assert empty["error"]["code"] == _SESSION_REFUSED

    bound = _decided(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="agent-1",
    ))
    assert bound["decision"] == "allow"


def test_local_guardian_refuses_an_empty_agent_id_once_bound(tmp_path: Path) -> None:
    """After binding, an envelope with an empty ``metadata.agent_id`` is refused, not waved through."""
    client = guardian_on_manifest(tmp_path)
    assert _decided(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="agent-1",
    ))["decision"] == "allow"

    empty = _post(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="",
    ))
    assert "result" not in empty, empty
    assert empty["error"]["code"] == _SESSION_REFUSED


def test_local_guardian_refuses_a_malformed_first_id_without_binding_to_it(tmp_path: Path) -> None:
    """A malformed first id is refused before it binds; a well-formed agent then binds and is exclusive."""
    client = guardian_on_manifest(tmp_path)

    malformed = _post(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="Claude Code",
    ))
    assert "result" not in malformed, malformed
    assert malformed["error"]["code"] == _SESSION_REFUSED

    # The refusal did not wedge the Guardian on the bad id.
    bound = _decided(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="claude-code",
    ))
    assert bound["decision"] == "allow"

    # And the binding that did take is the one-agent binding it always was.
    other = _post(client, make_request(
        "steps/toolCallRequest", tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()), agent_id="opencode",
    ))
    assert "result" not in other, other
    assert other["error"]["code"] == _SESSION_REFUSED


# ── The recorded time is the harness's time ────────────────────────────────────


def test_recorded_steps_carry_the_envelope_timestamp(tmp_path: Path) -> None:
    """Recorded start, message, completed tool, denied tool and end times equal their envelopes' times."""
    trace_path = tmp_path / "trace.jsonl"
    client = platform_guardian(trace_path, tmp_path / "logs", registered_agent_id=_REGISTERED)
    session = str(uuid.uuid4())
    # Seconds in the past (inside the skew window), so the time a step is
    # recorded cannot coincide with the time its envelope declares.
    base = datetime.now(timezone.utc) - timedelta(seconds=30)
    declared = {
        "start": base.isoformat(),
        "message": (base + timedelta(seconds=1, microseconds=111)).isoformat(),
        "request": (base + timedelta(seconds=2, microseconds=222)).isoformat(),
        "result": (base + timedelta(seconds=3, microseconds=333)).isoformat(),
        "blocked": (base + timedelta(seconds=4, microseconds=444)).isoformat(),
        "end": (base + timedelta(seconds=5, microseconds=555)).isoformat(),
    }
    message_id, request_id, blocked_id = (str(uuid.uuid4()) for _ in range(3))

    def hook(method: str, payload: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
        return _decided(client, make_request(method, payload, session_id=session, agent_id="claude-code", **kwargs))

    assert hook("steps/sessionStart", {}, timestamp=declared["start"])["decision"] == "allow"
    assert hook("steps/userMessage", user_message("hi"),
                request_id=message_id, timestamp=declared["message"])["decision"] == "allow"
    assert hook("steps/toolCallRequest", tool_call_request("ls -la"),
                request_id=request_id, timestamp=declared["request"])["decision"] == "allow"
    assert hook("steps/toolCallResult", tool_call_result("ls -la", request_id_ref=request_id),
                timestamp=declared["result"])["decision"] == "allow"
    assert hook("steps/toolCallRequest", tool_call_request("rm -rf /"),
                request_id=blocked_id, timestamp=declared["blocked"])["decision"] == "deny"
    hook("steps/sessionEnd", {"reason": "completed"}, timestamp=declared["end"])

    trace = read_trace(trace_path)
    starts = [step for step in trace if step["kind"] == "task.start"]
    assert len(starts) == 1, trace
    assert _at(starts[0]["timestamp"]) == _at(declared["start"])
    by_action = {step.get("action_id"): step for step in trace if step.get("action_id")}
    assert {message_id, request_id, blocked_id} <= by_action.keys(), trace
    assert by_action[blocked_id]["agent_id"] == _REGISTERED
    assert _declared_on(by_action[blocked_id]) == "claude-code"
    assert by_action[request_id]["output"] == {"raw": "ok", "exit_status": "success"}
    assert _at(by_action[request_id]["timestamp"]) == _at(declared["result"])
    assert _at(by_action[message_id]["timestamp"]) == _at(declared["message"])
    assert _at(by_action[blocked_id]["timestamp"]) == _at(declared["blocked"])
    ends = [step for step in trace if step["kind"] in ("task.end", "task.error")]
    assert len(ends) == 1, trace
    assert _at(ends[0]["timestamp"]) == _at(declared["end"])
