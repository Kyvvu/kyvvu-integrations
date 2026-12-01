"""CrewAI tool preflight sees a model call before its completion event arrives."""

from __future__ import annotations

from typing import Any
from unittest.mock import patch

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
    ToolUsageStartedEvent,
)
from crewai.hooks import HookAborted

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine import KyvvuSettings


def test_tool_started_during_model_call_is_blocked_before_late_model_completion(
    event_bus: Any,
) -> None:
    policy = {
        "name": "Do not read external resources after a model call starts",
        "enforcement_point": "step_execution",
        "rule_type": "step_not_after",
        "params": {
            "target_kinds": ["step.resource"],
            "target_verb": "GET",
            "forbidden_predecessor_kinds": ["step.model"],
        },
        "severity": "critical",
        "enabled": True,
    }
    kv = Kyvvu(
        agent_id="crew-agent",
        read_only_tools=["search_web"],  # type: ignore[call-arg]
        settings=KyvvuSettings(
            policies=[policy],
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        ),
    )
    listener = KyvvuCrewAIListener(kv)
    runner = kv.runner

    with patch.object(runner, "record", wraps=runner.record) as recorded:
        # A normal model call establishes that only its completion records an outcome.
        event_bus.emit(CrewKickoffStartedEvent(crew_name="completed-model"))
        recorded.reset_mock()
        event_bus.emit(LLMCallStartedEvent(call_id="model-completed", model="first-model"))
        assert not any(
            call.args[0].kind.value == "step.model"
            for call in recorded.call_args_list
        )
        event_bus.emit(LLMCallCompletedEvent(
            call_id="model-completed", response="finished answer",
        ))
        completed_models = [
            call.args[0]
            for call in recorded.call_args_list
            if call.args[0].kind.value == "step.model"
        ]
        assert len(completed_models) == 1
        assert completed_models[0].output["status"] == "success"
        event_bus.emit(CrewKickoffCompletedEvent(crew_name="completed-model", output="done"))

        recorded.reset_mock()
        event_bus.emit(CrewKickoffStartedEvent(crew_name="research"))
        recorded.reset_mock()
        event_bus.emit(LLMCallStartedEvent(call_id="model-1", model="test-model"))
        assert not any(
            call.args[0].kind.value == "step.model"
            for call in recorded.call_args_list
        )

        tool_aborted = False
        try:
            event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="tool-1"))
        except HookAborted:
            tool_aborted = True

        # CrewAI may deliver this only after the next tool's before hook.
        event_bus.emit(LLMCallCompletedEvent(call_id="model-1", response="late answer"))

    assert tool_aborted
    blocked_tools = [
        call.args[0]
        for call in recorded.call_args_list
        if call.args[0].step_name == "search_web"
        and (call.args[0].output or {}).get("status") == "blocked"
    ]
    # The engine recorded the blocked tool call inside evaluate() (D1); the
    # listener does not record it a second time.
    assert blocked_tools == []
    blocked = listener.blocked_exception
    assert blocked is not None
    assert blocked.result.recorded_seq is not None
    assert blocked.result.action_id
