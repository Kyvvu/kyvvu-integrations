"""Verify a crew with 2 sequential CrewAI Tasks stays within one Kyvvu task."""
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


def test_two_crewai_tasks_one_kyvvu_task(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """2 sequential CrewAI Tasks -> 1 Kyvvu task (one start, one end)."""
    # 1. Crew kickoff -> task.start
    event_bus.emit(CrewKickoffStartedEvent(crew_name="multi-task-crew"))

    # Verify task.start was emitted (first call; second is step.message)
    start_behavior = listener.kv.runner.evaluate.call_args_list[0][0][0]
    assert start_behavior.kind.value == "task.start"

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # -- Task 1: Researcher --
    agent1 = type("Agent", (), {"role": "researcher"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent1))

    task1 = type("Task", (), {"description": "research topic"})()
    event_bus.emit(TaskStartedEvent(task=task1))

    event_bus.emit(LLMCallStartedEvent(call_id="call-t1"))
    event_bus.emit(LLMCallCompletedEvent(call_id="call-t1"))

    event_bus.emit(ToolUsageStartedEvent(tool_name="search_web", event_id="t1"))
    event_bus.emit(ToolUsageFinishedEvent(tool_name="search_web", started_event_id="t1"))

    event_bus.emit(TaskCompletedEvent(task=task1))
    event_bus.emit(AgentExecutionCompletedEvent(agent=agent1))

    # Verify metadata on first LLM call
    first_llm = listener.kv.runner.evaluate.call_args_list[0][0][0]
    assert first_llm.properties.get("crewai", {}).get("agent_role") == "researcher"
    assert first_llm.properties.get("crewai", {}).get("task_description") == "research topic"

    # -- Task 2: Writer --
    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    agent2 = type("Agent", (), {"role": "writer"})()
    event_bus.emit(AgentExecutionStartedEvent(agent=agent2))

    task2 = type("Task", (), {"description": "write report"})()
    event_bus.emit(TaskStartedEvent(task=task2))

    event_bus.emit(LLMCallStartedEvent(call_id="call-t2"))
    event_bus.emit(LLMCallCompletedEvent(call_id="call-t2"))

    event_bus.emit(TaskCompletedEvent(task=task2))
    event_bus.emit(AgentExecutionCompletedEvent(agent=agent2))

    # Verify metadata switched to task 2
    second_llm = listener.kv.runner.evaluate.call_args_list[0][0][0]
    assert second_llm.properties.get("crewai", {}).get("agent_role") == "writer"
    assert second_llm.properties.get("crewai", {}).get("task_description") == "write report"

    # 3. Crew kickoff completes -> task.end
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="multi-task-crew"))

    # Verify task.end was recorded
    recorded_types = [
        call[0][0].kind.value
        for call in listener.kv.runner.record.call_args_list
    ]
    assert "task.end" in recorded_types
