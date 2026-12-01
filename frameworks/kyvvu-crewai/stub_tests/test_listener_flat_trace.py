"""KEY TEST: Full crew run produces correct flat behavioral trace.

Simulates: kickoff -> agent start -> LLM call -> tool call -> agent end ->
task complete -> kickoff complete. Verifies flat trace:
task.start -> step.model -> step.resource -> task.end.
No agent/task pseudo-steps.
"""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]  # stub
    AgentExecutionCompletedEvent,
    AgentExecutionStartedEvent,
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
    TaskCompletedEvent,
    TaskStartedEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)
from kyvvu_engine.schemas import Action, EvalResult

from kyvvu.schemas import TASK_BOUNDARY_KINDS


def _step_types(listener: object) -> list[str]:
    """Extract step-level (non-task) types from evaluate calls."""
    from unittest.mock import MagicMock
    runner: MagicMock = listener.kv.runner  # type: ignore[union-attr]
    return [
        call[0][0].kind.value
        for call in runner.evaluate.call_args_list
        if call[0][0].kind not in TASK_BOUNDARY_KINDS
    ]


def test_full_crew_run_flat_trace(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Full crew run produces flat trace: step.model, step.resource."""
    # 1. Crew kickoff -> task.start
    event_bus.emit(CrewKickoffStartedEvent(crew_name="research"))

    # Reset to count only step evaluations
    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # 2. Agent starts (metadata only, no behavior)
    agent = type("Agent", (), {"role": "researcher", "goal": "find info"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent))

    # 3. CrewAI Task starts (metadata only)
    task = type("Task", (), {"description": "research EU AI Act"})()
    event_bus.emit(TaskStartedEvent(task=task))

    # 4. LLM call -> step.model
    event_bus.emit(LLMCallStartedEvent(call_id="llm-1"))
    event_bus.emit(LLMCallCompletedEvent(call_id="llm-1"))

    # 5. Tool call -> step.resource
    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="t1"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="t1"))

    # 6. CrewAI Task completes (metadata only)
    event_bus.emit(TaskCompletedEvent(task=task))

    # 7. Agent finishes (metadata only)
    event_bus.emit(AgentExecutionCompletedEvent(agent=agent))

    # 8. Crew kickoff completes -> task.end
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="research"))

    # Verify flat trace — step-level behaviors (model + resource + message framing)
    step_types = _step_types(listener)
    assert step_types == ["step.model", "step.resource", "step.message"]


def test_no_agent_or_task_pseudo_steps(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Agent and Task events do NOT produce separate behaviors."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Emit agent/task metadata events
    agent = type("Agent", (), {"role": "writer"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent))
    task = type("Task", (), {"description": "write report"})()
    event_bus.emit(TaskStartedEvent(task=task))
    event_bus.emit(TaskCompletedEvent(task=task))
    event_bus.emit(AgentExecutionCompletedEvent(agent=agent))

    # No evaluate calls — these are metadata-only events
    assert listener.kv.runner.evaluate.call_count == 0
