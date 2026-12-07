"""Test tool usage events: step.resource with verb classification."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffStartedEvent,
    ToolUsageErrorEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult


def test_read_sounding_tool_without_declaration_records_post(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A search name does not make an undeclared tool read-only."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.resource"
    assert behavior.verb is not None
    assert behavior.verb.value == "POST"
    assert behavior.step_name == "search_web"


def test_write_tool_gets_verb_post(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """An undeclared send tool records POST."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="send_email"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.verb is not None
    assert behavior.verb.value == "POST"


def test_unclassified_tool_defaults_to_post(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """An undeclared tool without a read-like name records POST."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="calculator"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.verb is not None
    assert behavior.verb.value == "POST"


def test_tool_finished_records_success(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """ToolUsageFinishedEvent records the step."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="t1"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="t1"))

    assert listener.kv.runner.record.call_count == 1


def test_tool_error_records_failure(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """ToolUsageErrorEvent records step with error."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="t1"))
    event_bus.emit(ToolUsageErrorEvent(tool_name="search_web", error="network down", started_event_id="t1"))

    recorded = listener.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "failed"


def test_decorated_tool_is_refused_and_context_cleared(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """tool-call ownership applies to the CrewAI listener's tool events."""
    import pytest

    from kyvvu._task_context import _active_tools
    from kyvvu.exceptions import KyvvuConfigError

    @listener.kv.step(kind="step.resource", verb="GET")
    def search_web() -> str:
        return "x"

    event_bus.emit(CrewKickoffStartedEvent(crew_name="c"))
    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="t9"))
    with pytest.raises(KyvvuConfigError, match="already running and recording"):
        search_web()
    event_bus.emit(ToolUsageErrorEvent(tool_name="search_web", started_event_id="t9", error="boom"))
    assert _active_tools.get() == ()
