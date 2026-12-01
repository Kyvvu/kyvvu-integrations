"""Events resolve to their kickoff whatever order CrewAI handles them in (#800).

CrewAI runs synchronous handlers on a thread pool, so an agent's
``AgentExecutionStartedEvent`` can be handled before the ``TaskStartedEvent``
that is its parent, and the agent executor's internal ``FlowStartedEvent`` is
the parent of every tool and model event. Each used to log "CrewAI event has no
live kickoff" on a successful run.
"""

from __future__ import annotations

import logging
from typing import Any

import pytest
from crewai.events import (  # type: ignore[import-untyped]  # stub
    AgentExecutionStartedEvent,
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    FlowStartedEvent,
    TaskStartedEvent,
)


def test_an_event_handled_before_its_parent_still_reaches_the_kickoff(
    listener: Any, event_bus: Any, caplog: pytest.LogCaptureFixture,
) -> None:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew", event_id="kickoff"))
    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai"):
        # The agent's event is handled before the task event it belongs to.
        event_bus.emit(AgentExecutionStartedEvent(event_id="agent", parent_event_id="task"))
        event_bus.emit(TaskStartedEvent(event_id="task", parent_event_id="kickoff"))
        event_bus.emit(FlowStartedEvent(event_id="flow", parent_event_id="agent"))

    assert listener._event_runs["flow"] == "kickoff"
    assert listener._event_runs["task"] == "kickoff"
    assert not [r for r in caplog.records if "no live kickoff" in r.getMessage()]


def test_a_metadata_event_with_no_kickoff_is_not_logged(
    listener: Any, event_bus: Any, caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai"):
        event_bus.emit(FlowStartedEvent(event_id="users-own-flow"))
        event_bus.emit(TaskStartedEvent(event_id="t", parent_event_id="unknown"))
    assert not [r for r in caplog.records if "no live kickoff" in r.getMessage()]


def test_a_kickoff_completion_with_no_kickoff_is_still_logged(
    listener: Any, event_bus: Any, caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai"):
        event_bus.emit(CrewKickoffCompletedEvent(
            crew_name="crew", event_id="done", started_event_id="never-started",
        ))
    [record] = [r for r in caplog.records if "no live kickoff" in r.getMessage()]
    assert "CrewKickoffCompletedEvent" in record.getMessage()


def test_parent_links_are_dropped_when_the_last_run_finishes(listener: Any, event_bus: Any) -> None:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew", event_id="kickoff"))
    event_bus.emit(TaskStartedEvent(event_id="task", parent_event_id="kickoff"))
    event_bus.emit(CrewKickoffCompletedEvent(
        crew_name="crew", event_id="done", started_event_id="kickoff",
    ))
    assert listener._runs == {}
    assert listener._event_parents == {}
