# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Task decisions and terminal sessions, exercised through real ACS hooks."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._support import (
    ACS_GUARDIAN_MANIFEST,
    GuardianHooks,
    read_trace,
    tool_call_request,
    user_message,
)

START_POLICY = "Task starts require review"


def _start_policy(tmp_path: Path, *, severity: str) -> Path:
    """An ordinary manifest whose sole policy fires on task.start."""
    manifest = tmp_path / "task-start-policy.yaml"
    manifest.write_text(yaml.safe_dump({
        "name": "Task lifecycle", "version": "1.0.0",
        "policies": [{
            "name": START_POLICY,
            "rule_type": "not",
            "params": {"condition": {
                "rule_type": "field_in_list",
                "params": {"field": "kind", "values": ["task.start"]},
            }},
            "severity": severity,
            "enforcement_point": "step_execution",
        }],
    }), encoding="utf-8")
    return manifest


SCHEDULED_POLICY = "Scheduled activations are refused"


def _scheduled_message_policy(tmp_path: Path) -> Path:
    """An ordinary manifest whose sole policy fires on an inbound scheduled message."""
    manifest = tmp_path / "scheduled-message-policy.yaml"
    manifest.write_text(yaml.safe_dump({
        "name": "Scheduled activations", "version": "1.0.0",
        "policies": [{
            "name": SCHEDULED_POLICY,
            "rule_type": "not",
            "params": {"condition": {
                "rule_type": "field_in_list",
                "params": {"field": "properties.message.channel", "values": ["scheduled"]},
            }},
            "severity": "critical",
            "enforcement_point": "step_execution",
        }],
    }), encoding="utf-8")
    return manifest


def test_scheduled_trigger_opening_a_session_is_an_evaluated_task_start(tmp_path: Path) -> None:
    """With no task open, the activation is the task's start: a policy may refuse it, and then nothing is recorded."""
    trace_path = tmp_path / "trace.jsonl"
    hooks = GuardianHooks(_start_policy(tmp_path, severity="critical"), tmp_path / "logs", trace_path=trace_path)
    with hooks.client:
        result = hooks.post("steps/agentTrigger", {"trigger_type": "scheduled"})
        recorded = [step for step in read_trace(trace_path) if "seq" in step]

    assert result["decision"] == "deny", result
    assert result["reason_codes"] == ["kyvvu_block"], result
    assert {ref["policy_name"] for ref in result["policy_references"]} == {START_POLICY}, result
    assert recorded == [], recorded


def test_scheduled_trigger_in_an_open_session_is_an_evaluated_inbound_message(tmp_path: Path) -> None:
    """With the task open, the activation is a step.message GET on its channel, denied and recorded."""
    hooks = GuardianHooks(_scheduled_message_policy(tmp_path), tmp_path / "logs", trace_path=tmp_path / "trace.jsonl")
    request_id = str(uuid.uuid4())
    with hooks.client:
        # The implicit first-hook boundary is recorded without evaluation.
        assert hooks.post("steps/userMessage", user_message("prepare the task"))["decision"] == "allow"
        result = hooks.post("steps/agentTrigger", {"trigger_type": "scheduled"}, request_id=request_id)
        trace = hooks.trace()

    assert result["decision"] == "deny", result
    assert result["reason_codes"] == ["kyvvu_block"], result
    assert {ref["policy_name"] for ref in result["policy_references"]} == {SCHEDULED_POLICY}, result
    recorded = [step for step in trace if "seq" in step and step.get("action_id") == request_id]
    assert len(recorded) == 1, trace
    step = recorded[0]
    assert step["task_id"] == hooks.session_id
    assert (step["kind"], step["verb"]) == ("step.message", "GET"), step
    assert step["properties"]["message"]["channel"] == "scheduled", step
    evaluation = step["meta"]["kyvvu.eval"]
    assert evaluation["action"] == "block", step
    assert {policy["name"] for policy in evaluation["policies"] if policy["violated"]} == {SCHEDULED_POLICY}


def test_session_start_returns_its_warning_and_policy_references(tmp_path: Path) -> None:
    """A task.start warning allows the session and tells the harness which policy fired."""
    hooks = GuardianHooks(_start_policy(tmp_path, severity="high"), tmp_path / "logs")
    with hooks.client:
        result = hooks.post("steps/sessionStart", {})

    assert result["decision"] == "allow", result
    assert result["reason_codes"] == ["kyvvu_warn"], result
    assert {ref["policy_name"] for ref in result["policy_references"]} == {START_POLICY}, result
    assert all(ref["policy_id"] and ref["rule_id"] == "not" for ref in result["policy_references"]), result


def test_subagent_stop_after_child_session_end_allows_without_reopening_the_child(tmp_path: Path) -> None:
    """The parent's stop notification acknowledges an already-ended child task."""
    trace_path = tmp_path / "trace.jsonl"
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", trace_path=trace_path)
    parent = hooks.session_id
    child = str(uuid.uuid4())
    with hooks.client:
        assert hooks.post("steps/sessionStart", {})["decision"] == "allow"
        assert hooks.post("steps/subagentStart", {
            "subagent_session_id": child, "parent_session_id": parent,
            "parent_step_id": "delegate-research", "intent_derivation": "inherit_full",
        })["decision"] == "allow"
        hooks.session_id = child
        assert hooks.post("steps/sessionStart", {})["decision"] == "allow"
        assert hooks.post("steps/userMessage", user_message("research a topic"))["decision"] == "allow"
        assert hooks.post("steps/sessionEnd", {"reason": "completed"})["decision"] == "allow"
        hooks.session_id = parent

        stopped = hooks.post("steps/subagentStop", {"subagent_session_id": child, "outcome": "completed"})
        assert stopped["decision"] == "allow", stopped
        assert not stopped.get("reason_codes"), stopped
        assert hooks.post("steps/userMessage", user_message("continue the parent"))["decision"] == "allow"
        trace = hooks.trace()

    child_steps = [step for step in trace if step.get("task_id") == child and "seq" in step]
    assert [step["kind"] for step in child_steps] == ["task.start", "step.message", "task.end"], child_steps
    parent_steps = [step for step in trace if step.get("task_id") == parent and "seq" in step]
    assert [step["kind"] for step in parent_steps] == ["task.start", "step.message", "task.end"], parent_steps


@pytest.mark.parametrize("method,payload", [
    pytest.param("steps/sessionEnd", {"reason": "completed"}, id="duplicate-session-end"),
    pytest.param("steps/sessionStart", {}, id="late-session-start"),
    pytest.param("steps/agentTrigger", {"trigger_type": "scheduled"}, id="late-scheduled-trigger"),
    pytest.param("steps/userMessage", user_message("late message"), id="late-user-message"),
    pytest.param("steps/toolCallRequest", tool_call_request("ls -la"), id="late-tool-request"),
    pytest.param("steps/toolCallResult", {
        "tool": {"name": "Bash"}, "exit_status": "success", "outputs": [{"value": "done"}],
    }, id="late-tool-result"),
])
def test_hooks_after_session_end_allow_without_changing_the_closed_trace(
    tmp_path: Path, method: str, payload: dict[str, Any],
) -> None:
    """A finished task stays finished when another hook arrives with a fresh request id."""
    trace_path = tmp_path / "trace.jsonl"
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "logs", trace_path=trace_path)
    with hooks.client:
        assert hooks.post("steps/sessionStart", {})["decision"] == "allow"
        assert hooks.post("steps/userMessage", user_message("complete this task"))["decision"] == "allow"
        assert hooks.post("steps/sessionEnd", {"reason": "completed"})["decision"] == "allow"
        closed_trace = read_trace(trace_path)
        assert [step["kind"] for step in closed_trace if "seq" in step] == [
            "task.start", "step.message", "task.end",
        ]

        result = hooks.post(method, payload)
        assert result["decision"] == "allow", result
        assert not result.get("reason_codes"), result

    assert read_trace(trace_path) == closed_trace
