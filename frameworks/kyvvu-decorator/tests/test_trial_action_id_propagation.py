"""Offline trial steps carry action IDs into the recorded path."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from kyvvu_engine.schemas import Action, ActionKind, Behavior, EvalContext

from kyvvu import try_cmd


def _runner(action_id: str) -> MagicMock:
    runner = MagicMock()
    runner.evaluate.return_value = SimpleNamespace(
        action=Action.allow,
        action_id=action_id,
        risk_score=0.0,
        policies=[],
    )
    return runner


def _context() -> EvalContext:
    return EvalContext(agent_id="trial-agent", task_id="trial-task", environment="development")


def test_trial_records_the_action_id_returned_by_evaluation() -> None:
    runner = _runner("trial-step-42")
    step = Behavior(
        agent_id="trial-agent",
        task_id="trial-task",
        kind=ActionKind.step_exec,
        step_name="run_script",
    )

    try_cmd._evaluate(runner, step, _context())

    assert runner.record.call_args.args[0].action_id == "trial-step-42"


def test_trial_approval_gate_has_an_action_id_when_recorded() -> None:
    runner = _runner("retry-42")
    scenario = try_cmd._Scenario(
        agent_id="trial-agent",
        task_id="trial-task",
        risk_classification="minimal",
        allowed_tools=[],
        steps=[{"step_name": "run_script", "kind": "step.exec"}],
        origin="test",
    )
    blocked = try_cmd._Decision(
        step_name="run_script",
        kind="step.exec",
        verb=None,
        action="block",
        risk_score=1.0,
        violated=[],
        details={},
    )

    try_cmd._render_gate_epilogue(runner, _context(), scenario, [blocked])

    gate = runner.record.call_args_list[0].args[0]
    assert gate.kind == ActionKind.step_gate
    assert isinstance(gate.action_id, str) and gate.action_id
