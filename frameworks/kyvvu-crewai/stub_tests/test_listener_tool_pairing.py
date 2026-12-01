"""Test parallel tool call tracking via event_id pairing."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffStartedEvent,
    ToolUsageErrorEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult


def test_parallel_tool_calls_all_recorded(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """4 parallel tool starts followed by 4 finishes — all 4 recorded."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Fire 4 starts
    for i in range(4):
        event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id=f"ev-{i}"))

    # Fire 4 finishes
    for i in range(4):
        event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id=f"ev-{i}"))

    assert listener.kv.runner.record.call_count == 4


def test_tool_finished_matches_by_started_event_id(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Finish event with started_event_id='A' pairs to start with event_id='A'."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="A"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="A"))

    assert listener.kv.runner.record.call_count == 1
    recorded = listener.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "success"


def test_tool_finished_without_matching_start_is_noop(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Finish event with unknown started_event_id is silently ignored."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="unknown"))

    assert listener.kv.runner.record.call_count == 0


def test_tool_error_matches_correctly(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """ToolUsageErrorEvent pairs via started_event_id."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="B"))
    event_bus.emit(ToolUsageErrorEvent(tool_name="search_web", error="timeout", started_event_id="B"))

    assert listener.kv.runner.record.call_count == 1
    recorded = listener.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "failed"
    assert "timeout" in recorded.output["error"]
