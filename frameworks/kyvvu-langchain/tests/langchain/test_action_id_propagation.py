"""LangChain callback outcomes keep the action ID from their evaluation."""

from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, Behavior


def _accept_recorded_step(accepted: list[Behavior], step: Behavior) -> Behavior:
    """Model the runner's required step ID so swallowed writes are observable."""
    if step.kind.value.startswith("step.") and not getattr(step, "action_id", None):
        raise ValueError("step outcome requires action_id")
    accepted.append(step)
    return step


def test_parallel_tool_callbacks_keep_their_own_evaluation_ids(handler) -> None:  # type: ignore[no-untyped-def]
    root, first, second = uuid4(), uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    runner = handler.kv.runner
    runner.reset_mock()
    runner.evaluate.side_effect = [
        SimpleNamespace(action=Action.allow, action_id="decision-a"),
        SimpleNamespace(action=Action.allow, action_id="decision-b"),
    ]

    handler.on_tool_start({"name": "lookup"}, "first", run_id=first, parent_run_id=root)
    handler.on_tool_start({"name": "lookup"}, "second", run_id=second, parent_run_id=root)
    handler.on_tool_end("second result", run_id=second, parent_run_id=root)
    handler.on_tool_end("first result", run_id=first, parent_run_id=root)

    assert runner.evaluate.call_count == 2
    assert [call.args[0].action_id for call in runner.record.call_args_list] == [
        "decision-b", "decision-a",
    ]


def test_failed_tool_callback_records_its_evaluation_id(handler) -> None:  # type: ignore[no-untyped-def]
    root, tool = uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    runner = handler.kv.runner
    runner.reset_mock()
    runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="failed-tool-42")
    accepted: list[Behavior] = []
    runner.record.side_effect = lambda step: _accept_recorded_step(accepted, step)

    handler.on_tool_start({"name": "lookup"}, "query", run_id=tool, parent_run_id=root)
    handler.on_tool_error(TimeoutError("timeout"), run_id=tool, parent_run_id=root)

    failed = [step for step in accepted if (step.output or {}).get("status") == "failed"]
    assert len(failed) == 1
    assert failed[0].action_id == "failed-tool-42"


def test_blocked_tool_callback_leaves_recording_to_the_engine(handler) -> None:  # type: ignore[no-untyped-def]
    """The engine records the block under the denied id (D1); the handler must not."""
    root, tool = uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    runner = handler.kv.runner
    runner.reset_mock()
    blocked = SimpleNamespace(
        action=Action.block, action_id="blocked-tool-42", risk_score=1.0, policies=[],
    )
    runner.evaluate.side_effect = KyvvuBlockedError(blocked, step_name="lookup")
    accepted: list[Behavior] = []
    runner.record.side_effect = lambda step: _accept_recorded_step(accepted, step)

    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start({"name": "lookup"}, "query", run_id=tool, parent_run_id=root)

    blocked_steps = [step for step in accepted if (step.output or {}).get("status") == "blocked"]
    assert blocked_steps == []
    assert all(step.action_id != "blocked-tool-42" for step in accepted)
