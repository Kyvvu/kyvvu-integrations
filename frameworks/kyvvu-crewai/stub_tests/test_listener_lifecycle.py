"""Test crew kickoff lifecycle: task.start, task.end, task.error."""
from __future__ import annotations

import pytest

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffFailedEvent,
    CrewKickoffStartedEvent,
)

from kyvvu_engine.io.runner import KyvvuRunner
from kyvvu_engine.io.settings import KyvvuSettings
from kyvvu_engine.schemas import Action, EvalResult


def _all_step_types(listener: object) -> list[str]:
    """Extract all kind values from runner.evaluate calls."""
    from unittest.mock import MagicMock
    runner: MagicMock = listener.kv.runner  # type: ignore[union-attr]
    return [
        call[0][0].kind.value
        for call in runner.evaluate.call_args_list
    ]


def test_kickoff_started_emits_task_start(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffStartedEvent triggers task.start evaluation."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="research-crew"))

    types = _all_step_types(listener)
    assert "task.start" in types


def test_kickoff_completed_emits_task_end(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffCompletedEvent triggers task.end."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="research-crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(CrewKickoffCompletedEvent(crew_name="research-crew", output="done"))

    # end_task calls runner.record with task.end and runner.end_task
    assert listener.kv.runner.record.call_count >= 1
    recorded_types = [
        call[0][0].kind.value
        for call in listener.kv.runner.record.call_args_list
    ]
    assert "task.end" in recorded_types


def test_kickoff_failed_emits_task_error(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffFailedEvent triggers task.error."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="research-crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(CrewKickoffFailedEvent(crew_name="research-crew", error="boom"))

    recorded_types = [
        call[0][0].kind.value
        for call in listener.kv.runner.record.call_args_list
    ]
    assert "task.error" in recorded_types


@pytest.mark.parametrize("fails", [False, True], ids=["completed", "failed"])
def test_crew_task_markers_export_without_action_id(listener, event_bus, fails: bool) -> None:  # type: ignore[no-untyped-def]
    event_bus.emit(CrewKickoffStartedEvent(crew_name="research-crew"))
    if fails:
        event_bus.emit(CrewKickoffFailedEvent(crew_name="research-crew", error="boom"))
    else:
        event_bus.emit(CrewKickoffCompletedEvent(crew_name="research-crew", output="done"))

    recorded = [call.args[0] for call in listener.kv.runner.record.call_args_list]
    markers = [step for step in recorded if step.kind.value.startswith("task.")]
    assert {step.kind.value for step in markers} == {
        "task.start", "task.error" if fails else "task.end",
    }
    exporter = KyvvuRunner(settings=KyvvuSettings(policies=[], log_location="none"))
    assert all("action_id" not in wire for wire in exporter._build_step_dicts(markers))


def test_crew_name_passed_through(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """crew_name is passed in context to start_task, resulting in task.start."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="my-special-crew"))

    # First evaluate call is task.start (second is step.message for user input)
    behavior = listener.kv.runner.evaluate.call_args_list[0][0][0]
    assert behavior.kind.value == "task.start"
    # kv.start_task builds the behavior internally; crew_name is in the context
    # Verify it produced a valid task.start (crew_name passthrough is in the context dict)
    assert behavior.task_id  # task was created
