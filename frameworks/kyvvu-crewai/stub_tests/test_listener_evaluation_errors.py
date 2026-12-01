"""Evaluation failures must stop CrewAI tool and model calls."""
from __future__ import annotations

import pytest
from crewai.hooks import HookAborted

from crewai.events import (
    CrewKickoffStartedEvent,
    LLMCallStartedEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError, PolicyLoadError
from kyvvu_engine.schemas import Action, EvalResult


def test_cold_start_policy_load_error_stops_crew_before_its_first_call(
    listener, event_bus,
) -> None:
    """A crew kickoff propagates a real policy-load failure from a cold runner."""
    listener.kv = Kyvvu(
        agent_id="agent-crewai-001",
        policies=[{
            "id": 1, "name": "unloadable-rule", "enforcement_point": "step_execution",
            "rule_type": "rule_that_does_not_exist", "params": {},
            "severity": "critical", "enabled": True,
        }],
        log_location="none",
    )

    with pytest.raises(PolicyLoadError, match="unloadable-rule"):
        event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    assert listener.kv._active_tasks == set()


def _emit_started(event_bus, event_type: str) -> None:
    if event_type == "tool":
        event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="tool-1"))
    else:
        event_bus.emit(LLMCallStartedEvent(call_id="model-1", model="model"))


@pytest.mark.parametrize("event_type", ["tool", "llm"])
@pytest.mark.parametrize("error_type", [PolicyLoadError, RuntimeError])
def test_tool_and_model_hooks_abort_on_policy_evaluation_errors(
    listener, event_bus, event_type: str, error_type: type[Exception],
) -> None:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    listener.kv.runner.evaluate.reset_mock()
    listener.kv.runner.record.reset_mock()
    failure = error_type("policy evaluation failed")
    listener.kv.runner.evaluate.side_effect = failure

    try:
        with pytest.raises(HookAborted) as raised:
            _emit_started(event_bus, event_type)
        assert raised.value.__cause__ is failure
        listener.kv.runner.evaluate.assert_called_once()
        recorded_calls = [call.args[0] for call in listener.kv.runner.record.call_args_list]
        assert len(recorded_calls) == 2
        recorded = recorded_calls[0]
        assert recorded.output == {
            "status": "failed", "error": str(failure),
            "error_type": error_type.__name__,
        }
        assert recorded_calls[1].kind.value == "task.error"
        assert listener.kv._active_tasks == set()
    finally:
        if event_type == "tool":
            from kyvvu._task_context import _active_tools
            _active_tools.set(())


@pytest.mark.parametrize("event_type", ["tool", "llm"])
def test_tool_and_model_events_keep_allow_and_block_decisions(
    listener, event_bus, event_type: str,
) -> None:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    _emit_started(event_bus, event_type)
    if event_type == "tool":
        event_bus.emit(ToolUsageFinishedEvent(started_event_id="tool-1"))
        assert any(
            (call.args[0].output or {}).get("status") == "success"
            for call in listener.kv.runner.record.call_args_list
        )
    else:
        from crewai.events import LLMCallCompletedEvent
        event_bus.emit(LLMCallCompletedEvent(call_id="model-1", response="answer"))
        assert any(
            (call.args[0].output or {}).get("status") == "success"
            for call in listener.kv.runner.record.call_args_list
        )

    block = KyvvuBlockedError(
        EvalResult(action=Action.block, risk_score=1.0), step_name="blocked_step",
    )
    listener.kv.runner.evaluate.side_effect = block
    with pytest.raises(HookAborted) as raised:
        _emit_started(event_bus, event_type)
    assert raised.value.__cause__ is block
