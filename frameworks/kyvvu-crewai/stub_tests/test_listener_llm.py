"""Test LLM call events: step.model without a verb."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallFailedEvent,
    LLMCallStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult


def test_llm_started_emits_step_model(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """LLMCallStartedEvent triggers step.model evaluation without a verb."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(call_id="call-1"))

    assert listener.kv.runner.evaluate.call_count == 1
    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.model"
    assert behavior.verb is None


def test_llm_completed_records_success(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """LLMCallCompletedEvent records the step with success status."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(call_id="call-2"))
    event_bus.emit(LLMCallCompletedEvent(call_id="call-2", response="hello"))

    assert listener.kv.runner.record.call_count == 1
    recorded = listener.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "success"
    assert recorded.output["result"] == "hello"


def test_llm_failed_records_error(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """LLMCallFailedEvent records the step with error."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(call_id="call-3"))
    event_bus.emit(LLMCallFailedEvent(call_id="call-3", error="API timeout"))

    assert listener.kv.runner.record.call_count == 1
    recorded = listener.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "failed"
    assert "API timeout" in recorded.output["error"]
