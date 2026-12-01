"""CrewAI outcomes carry the action ID returned for their matching start event."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    ToolUsageErrorEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)
from crewai.hooks import HookAborted

from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, Behavior


def _accept_recorded_step(accepted: list[Behavior], step: Behavior) -> Behavior:
    """Model the runner's required step ID so swallowed writes are observable."""
    if step.kind.value.startswith("step.") and not getattr(step, "action_id", None):
        raise ValueError("step outcome requires action_id")
    accepted.append(step)
    return step


def test_parallel_tool_finishes_keep_their_own_evaluation_ids(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    runner = listener.kv.runner
    runner.reset_mock()
    runner.evaluate.side_effect = [
        SimpleNamespace(action=Action.allow, action_id="decision-a"),
        SimpleNamespace(action=Action.allow, action_id="decision-b"),
    ]

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="event-a"))
    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="event-b"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="event-b"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="event-a"))

    assert runner.evaluate.call_count == 2
    assert [call.args[0].action_id for call in runner.record.call_args_list] == [
        "decision-b", "decision-a",
    ]


def test_failed_tool_callback_records_its_evaluation_id(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    runner = listener.kv.runner
    runner.reset_mock()
    runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="failed-tool-42")
    accepted: list[Behavior] = []
    runner.record.side_effect = lambda step: _accept_recorded_step(accepted, step)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="event-failed"))
    event_bus.emit(ToolUsageErrorEvent(
        tool_name="search_web", started_event_id="event-failed", error="timeout",
    ))

    failed = [step for step in accepted if (step.output or {}).get("status") == "failed"]
    assert len(failed) == 1
    assert failed[0].action_id == "failed-tool-42"


def test_blocked_tool_callback_leaves_recording_to_the_engine(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """The engine records the block under the denied id (D1); the listener must not."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    runner = listener.kv.runner
    runner.reset_mock()
    blocked = SimpleNamespace(
        action=Action.block, action_id="blocked-tool-42", risk_score=1.0, policies=[],
    )
    runner.evaluate.side_effect = KyvvuBlockedError(blocked, step_name="search_web")
    accepted: list[Behavior] = []
    runner.record.side_effect = lambda step: _accept_recorded_step(accepted, step)

    with pytest.raises(HookAborted):
        event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="event-blocked"))

    blocked_steps = [step for step in accepted if (step.output or {}).get("status") == "blocked"]
    assert blocked_steps == []
    assert all(step.action_id != "blocked-tool-42" for step in accepted)


def test_direct_kickoff_message_has_its_evaluation_id_and_is_recorded(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    runner = listener.kv.runner
    runner._engine._store.get_applicable.return_value = [
        SimpleNamespace(rule_type="field_not_empty", params={"field": "step_name"}),
    ]
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    runner.reset_mock()
    runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="final-answer-42")
    accepted: list[Behavior] = []
    runner.record.side_effect = lambda step: _accept_recorded_step(accepted, step)

    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew", output="final answer"))

    outbound_evaluations = [
        call.args[0] for call in runner.evaluate.call_args_list
        if call.args[0].step_name == "crew_output"
    ]
    assert len(outbound_evaluations) == 1
    assert outbound_evaluations[0].input == {"outputs": "final answer"}
    outbound = [step for step in accepted if step.step_name == "crew_output"]
    assert len(outbound) == 1
    assert outbound[0].kind.value == "step.message"
    assert outbound[0].output is not None
    assert outbound[0].output["status"] == "success"
    assert outbound[0].action_id == "final-answer-42"
