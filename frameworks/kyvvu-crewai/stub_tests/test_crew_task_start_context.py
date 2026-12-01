"""Crew kickoff declares its agent context before task.start policy evaluation."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from crewai.events import (  # type: ignore[import-untyped]
    CrewKickoffCompletedEvent,
    CrewKickoffFailedEvent,
    CrewKickoffStartedEvent,
)

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu.schemas import ActionKind


def test_crew_kickoff_presents_framework_and_agent_context_to_policy(event_bus) -> None:  # type: ignore[no-untyped-def]
    client = Kyvvu(
        api_url="http://test", api_key="KvKey-test", agent_key="crew-agent",
        agent_id="agent-1", environment="development", risk_classification="high",
    )
    client._runner = MagicMock()
    KyvvuCrewAIListener(client)

    event_bus.emit(CrewKickoffStartedEvent(crew_name="Support crew"))

    evaluated = client.runner.evaluate.call_args_list[0].args[0]
    recorded = client.runner.record.call_args_list[0].args[0]
    for start in (evaluated, recorded):
        assert start.kind == ActionKind.task_start
        assert start.properties["agent"] == {
            "risk_classification": "high",
            "environment": "development",
            "framework": "crewai",
        }
        assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()


@pytest.mark.parametrize("ending", [ActionKind.task_end, ActionKind.task_error])
def test_crew_completion_and_failure_omit_redundant_task_fields(event_bus, ending: ActionKind) -> None:  # type: ignore[no-untyped-def]
    client = Kyvvu(agent_id="agent-1")
    client._runner = MagicMock()
    KyvvuCrewAIListener(client)
    event_bus.emit(CrewKickoffStartedEvent(crew_name="Support crew"))

    if ending == ActionKind.task_end:
        event_bus.emit(CrewKickoffCompletedEvent(crew_name="Support crew", output="done"))
    else:
        event_bus.emit(CrewKickoffFailedEvent(crew_name="Support crew", error=RuntimeError("failed")))

    evaluated = [call.args[0] for call in client.runner.evaluate.call_args_list]
    recorded = [call.args[0] for call in client.runner.record.call_args_list]
    for markers in (evaluated, recorded):
        boundary = next(marker for marker in markers if marker.kind == ending)
        assert not {"status", "name", "description"} & boundary.properties.get("task", {}).keys()
