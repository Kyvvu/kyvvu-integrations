"""Verify task_description appears in step properties.crewai when a CrewAI Task is active."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffStartedEvent,
    LLMCallStartedEvent,
    TaskCompletedEvent,
    TaskStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult


def test_task_description_in_step_properties(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """properties.crewai.task_description is set when a CrewAI Task is active."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    task = type("Task", (), {"description": "research EU AI Act"})()
    event_bus.emit(TaskStartedEvent(task=task))
    event_bus.emit(LLMCallStartedEvent(call_id="test-call"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties.get("crewai", {}).get("task_description") == "research EU AI Act"


def test_task_description_clears_after_completion(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """After TaskCompletedEvent, task_description is gone."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    task = type("Task", (), {"description": "research EU AI Act"})()
    event_bus.emit(TaskStartedEvent(task=task))
    event_bus.emit(TaskCompletedEvent(task=task))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(call_id="test-call"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    crewai_props = behavior.properties.get("crewai", {})
    assert "task_description" not in crewai_props


def test_task_metadata_is_metadata_only(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Task metadata does NOT change kind or produce separate behaviors."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    task = type("Task", (), {"description": "do things"})()
    event_bus.emit(TaskStartedEvent(task=task))
    event_bus.emit(TaskCompletedEvent(task=task))

    # No evaluate calls — these are metadata-only events
    assert listener.kv.runner.evaluate.call_count == 0
