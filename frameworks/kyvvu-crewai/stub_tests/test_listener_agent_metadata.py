"""Verify agent_role appears in step properties.crewai when an agent is active."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    AgentExecutionCompletedEvent,
    AgentExecutionStartedEvent,
    CrewKickoffStartedEvent,
    LLMCallStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult


def test_agent_role_in_step_properties(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """properties.crewai.agent_role is set when an agent is active."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    agent = type("Agent", (), {"role": "researcher"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent))
    event_bus.emit(LLMCallStartedEvent(call_id="test-call"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties.get("crewai", {}).get("agent_role") == "researcher"


def test_agent_role_clears_after_completion(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Once AgentExecutionCompletedEvent fires, later steps carry no agent_role."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    agent = type("Agent", (), {"role": "researcher"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent))
    event_bus.emit(AgentExecutionCompletedEvent(agent=agent))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(call_id="test-call"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    crewai_props = behavior.properties.get("crewai", {})
    assert "agent_role" not in crewai_props


def test_agent_metadata_does_not_affect_step_type(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Agent metadata does NOT change kind — it stays step.model."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    agent = type("Agent", (), {"role": "writer"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent))
    event_bus.emit(LLMCallStartedEvent(call_id="test-call"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.model"
