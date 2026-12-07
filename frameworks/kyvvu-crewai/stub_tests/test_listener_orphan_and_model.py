"""the adapter contract P2.4 + P2.5: orphaned events are blocked; llm step carries model.

P2.4 — tool/LLM events arriving with no active crew task (before
crew_kickoff_started, or after a block cleared the task) must be blocked
rather than emitted with an empty task_id.

P2.5 — llm_call_started carries properties.model from the real
LLMCallStartedEvent.model attribute.
"""
from __future__ import annotations

import pytest
from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffStartedEvent,
    LLMCallStartedEvent,
    ToolUsageStartedEvent,
)
from crewai.hooks import HookAborted

from kyvvu_engine.schemas import Action, EvalResult


def test_tool_event_without_active_task_is_blocked(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A tool event before any crew kickoff must abort without emitting a step."""
    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # No crew_kickoff_started emitted → _crew_task_id is None.
    with pytest.raises(HookAborted):
        event_bus.emit(ToolUsageStartedEvent(tool_name="search_web"))

    listener.kv.runner.evaluate.assert_not_called()
    listener.kv.runner.record.assert_not_called()


def test_llm_event_without_active_task_is_blocked(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """An LLM event before any crew kickoff must abort without emitting a step."""
    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    with pytest.raises(HookAborted):
        event_bus.emit(LLMCallStartedEvent(model="gpt-4o", call_id="c1"))

    listener.kv.runner.evaluate.assert_not_called()
    listener.kv.runner.record.assert_not_called()


def test_llm_step_carries_model_name_property(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """llm_call_started → step.model with properties.model from event.model."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(LLMCallStartedEvent(model="gpt-4o-mini", call_id="c2"))

    behavior = listener.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.model"
    assert behavior.properties["model"] == "gpt-4o-mini"
