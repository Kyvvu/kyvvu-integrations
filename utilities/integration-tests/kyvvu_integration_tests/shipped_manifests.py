"""Run tool calls, as an integration's template records them, against a shipped manifest."""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any
from uuid import uuid4

from kyvvu_engine import ActionKind, Behavior, EvalContext, KyvvuBlockedError, KyvvuRunner
from kyvvu_templates import BehaviorTemplate

APPROVAL = "approval"


def decisions(manifest: Path, template: Path, events: Iterable[dict[str, Any] | str]) -> list[tuple[str, set[str]]]:
    """Return the decision and the violated policies for each event of one task.

    ``APPROVAL`` among the events records a passed human approval, and gets no entry.
    """
    behavior_template = BehaviorTemplate.from_path(template)
    runner = KyvvuRunner(policy_file=str(manifest), api_key="", log_location="none", sweep_enabled=False)
    context = EvalContext(agent_id="agent", task_id="task")
    result: list[tuple[str, set[str]]] = []

    def envelope() -> dict[str, Any]:
        return {"agent_id": "agent", "task_id": "task", "action_id": str(uuid4())}

    try:
        runner.record(Behavior(**envelope(), kind=ActionKind.task_start, step_name="start"))
        for event in events:
            if isinstance(event, str):  # APPROVAL
                runner.record(Behavior(**envelope(), kind=ActionKind.step_gate, step_name="approval",
                                       properties={"kind": "human"}, output={"decision": "pass"}))
                continue
            step = behavior_template.capture(event, **envelope())
            try:
                verdict = runner.evaluate(step, context)
            except KyvvuBlockedError as error:
                verdict = error.result
            else:
                runner.record(step.model_copy(update={"output": {"status": "success"}}))
            result.append((verdict.action.value, {policy.name for policy in verdict.policies if policy.violated}))
    finally:
        runner.stop()
    return result
