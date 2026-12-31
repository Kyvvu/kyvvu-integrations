"""The verdict of the engine reaches Claude, and the answer of the user reaches the engine."""
from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from tests.support import Recording

CALL = {"tool_name": "Bash", "tool_input": {"command": "ls"}, "tool_use_id": "call-1"}


def no_shell(severity: str) -> dict[str, Any]:
    return {"name": "No shell", "rule_type": "not", "severity": severity, "enforcement_point": "step_execution",
            "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.exec"}}}}


APPROVAL = {"name": "Shell needs an approval", "rule_type": "step_requires_gate", "severity": "critical",
            "enforcement_point": "step_execution",
            "params": {"target_kinds": ["step.exec"], "gate_kind": "human", "bind": "action"}}


@pytest.fixture
def governed(request: pytest.FixtureRequest) -> Iterator[Recording]:
    active = Recording(request.param)
    active.send("UserPromptSubmit", prompt="Hello")
    yield active
    active.close()


def decision(answer: dict[str, Any]) -> tuple[str, str]:
    output = answer["hookSpecificOutput"]
    assert output["hookEventName"] == "PreToolUse"
    return output["permissionDecision"], output["permissionDecisionReason"]


def steps(recording: Recording) -> list[tuple[str, Any]]:
    """The identifier and the outcome of each tool call and approval that the engine holds."""
    return [(str(step.action_id), step.output.get("decision") or step.output.get("status"))
            for step in recording.history() if step.kind.value in ("step.exec", "step.gate")]


@pytest.mark.parametrize("governed", [[], [APPROVAL]], indirect=True)
def test_an_allowed_call_runs_without_a_question(governed: Recording) -> None:
    assert governed.send("PreToolUse", tool_name="Read", tool_input={"file_path": "a"}, tool_use_id="call-0") == {}


@pytest.mark.parametrize("governed", [[no_shell("critical")], [no_shell("critical"), APPROVAL]], indirect=True)
def test_a_block_is_a_deny_that_no_approval_can_lift(governed: Recording) -> None:
    verdict, reason = decision(governed.send("PreToolUse", **CALL))
    assert verdict == "deny"
    assert reason.startswith("[kyvvu] Blocked by policy: No shell")
    assert steps(governed) == [("call-1", "blocked")]


@pytest.mark.parametrize(("governed", "expected"), [
    ([no_shell("high")], [("call-1.approval", "pass"), ("call-1", "ok")]),
    ([APPROVAL], [("call-1", "blocked"), ("call-1.approval", "pass"), ("call-1.approved", "ok")]),
], indirect=["governed"])
def test_an_approved_call_runs_after_a_passed_gate(governed: Recording, expected: list[tuple[str, str]]) -> None:
    assert decision(governed.send("PreToolUse", **CALL))[0] == "ask"
    governed.send("PostToolUse", **CALL, tool_response="done")
    assert steps(governed) == expected
    gate = next(step for step in governed.history() if step.kind.value == "step.gate")
    assert (gate.properties["kind"], gate.properties["approves"]) == ("human", "call-1")


@pytest.mark.parametrize("governed", [[APPROVAL]], indirect=True)
def test_an_approval_counts_for_one_call(governed: Recording) -> None:
    governed.send("PreToolUse", **CALL)
    governed.send("PostToolUse", **CALL, tool_response="done")
    assert decision(governed.send("PreToolUse", **{**CALL, "tool_use_id": "call-2"}))[0] == "ask"


@pytest.mark.parametrize(("governed", "call"), [
    ([no_shell("high")], ("call-1", "abandoned")), ([APPROVAL], ("call-1", "blocked")),
], indirect=["governed"])
def test_a_refusal_of_the_user_is_a_denied_gate(governed: Recording, call: tuple[str, str]) -> None:
    kept: list[Any] = []
    end_task = governed.runner.end_task

    def end(task_id: str, agent_id: str | None = None) -> None:
        kept.extend(steps(governed))
        end_task(task_id, agent_id=agent_id)

    governed.runner.end_task = end  # type: ignore[method-assign]
    governed.send("PreToolUse", **CALL)
    governed.send("Stop", last_assistant_message="I did not run it.")
    assert sorted(kept) == sorted([call, ("call-1.approval", "deny")])


@pytest.mark.parametrize(("governed", "call"), [
    ([no_shell("high")], ("call-1", "denied")), ([APPROVAL], ("call-1", "blocked")),
], indirect=["governed"])
def test_a_refusal_of_claude_is_not_an_approval(governed: Recording, call: tuple[str, str]) -> None:
    governed.send("PreToolUse", **CALL)
    governed.send("PermissionDenied", **CALL, reason="auto mode")
    assert sorted(steps(governed)) == sorted([call, ("call-1.approval", "deny")])


@pytest.mark.parametrize("governed", [[no_shell("critical")]], indirect=True)
def test_a_refused_call_that_ran_anyway_is_logged_as_run(governed: Recording) -> None:
    governed.tool("Bash", command="ls")
    assert steps(governed) == [("call-1", "blocked"), ("call-1.executed", "ok")]


@pytest.mark.parametrize("governed", [[{**no_shell("critical"), "name": "Unknown", "params": {
    "condition": {"rule_type": "current_is", "params": {"kind": "step.unknown"}}}}]], indirect=True)
def test_a_call_that_is_too_large_to_map_is_checked_as_unknown(governed: Recording) -> None:
    answer = governed.send("PreToolUse", tool_name="Bash", tool_input={"command": "x" * 300_000}, tool_use_id="call-1")
    assert decision(answer) == ("deny", "[kyvvu] Blocked by policy: Unknown")
