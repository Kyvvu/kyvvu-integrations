"""Concurrent CrewAI kickoffs keep their policy decisions and traces separate."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from typing import Any

import pytest
from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
    ToolUsageFinishedEvent,
    ToolUsageStartedEvent,
)
from crewai.hooks import HookAborted

from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, EvalResult


def _emit_from_worker(event_bus: Any, *events: object) -> None:
    """Deliver a related event sequence in one fresh CrewAI-style worker."""
    def deliver() -> None:
        for event in events:
            event_bus.emit(event)

    with ThreadPoolExecutor(max_workers=1) as workers:
        workers.submit(deliver).result()


def _task_starts(listener: Any) -> list[str]:
    return [
        call.args[0].task_id
        for call in listener.kv.runner.evaluate.call_args_list
        if call.args[0].kind.value == "task.start"
    ]


def test_another_kickoff_preserves_a_blocked_runs_decision_and_task(listener: Any, event_bus: Any) -> None:
    blocked = KyvvuBlockedError(
        EvalResult(action=Action.block, risk_score=1.0), step_name="user_input"
    )

    def block_first_input(behavior: Any, context: Any) -> EvalResult:
        if behavior.kind.value == "step.message" and behavior.step_name == "user_input":
            raise blocked
        return EvalResult(action=Action.allow, risk_score=0.0)

    listener.kv.runner.evaluate.side_effect = block_first_input
    kickoff_a = CrewKickoffStartedEvent(
        crew_name="research", event_id="kickoff-a", source_fingerprint="shared-crew"
    )
    try:
        _emit_from_worker(event_bus, kickoff_a)
    except KyvvuBlockedError as exc:
        assert exc is blocked
    else:
        raise AssertionError("run A's input should have been blocked")

    task_a = _task_starts(listener)[0]
    listener.kv.runner.evaluate.side_effect = None
    _emit_from_worker(
        event_bus,
        CrewKickoffStartedEvent(
            crew_name="research", event_id="kickoff-b", source_fingerprint="shared-crew"
        ),
    )
    task_b = _task_starts(listener)[1]
    assert task_a != task_b

    try:
        _emit_from_worker(
            event_bus,
            ToolUsageStartedEvent(
                tool_name="send_private_data", event_id="late-a-tool",
                parent_event_id="kickoff-a", source_fingerprint="shared-crew",
            ),
        )
    except (HookAborted, KyvvuBlockedError):
        pass
    else:
        raise AssertionError("run A's late tool call must remain blocked")

    assert not any(
        call.args[0].task_id == task_b and call.args[0].kind.value == "step.resource"
        for call in listener.kv.runner.evaluate.call_args_list
    )

    _emit_from_worker(
        event_bus,
        ToolUsageStartedEvent(
            tool_name="search_public_data", event_id="b-tool",
            parent_event_id="kickoff-b", source_fingerprint="shared-crew",
        ),
        ToolUsageFinishedEvent(
            tool_name="search_public_data", started_event_id="b-tool",
            parent_event_id="kickoff-b", source_fingerprint="shared-crew", output="public",
        ),
    )
    allowed_b_steps = [
        call.args[0] for call in listener.kv.runner.evaluate.call_args_list
        if call.args[0].kind.value == "step.resource"
        and call.args[0].step_name == "search_public_data"
    ]
    assert len(allowed_b_steps) == 1
    assert allowed_b_steps[0].task_id == task_b
    assert any(
        call.args[0].kind.value == "step.resource"
        and call.args[0].step_name == "search_public_data"
        and call.args[0].task_id == task_b
        and call.args[0].output["status"] == "success"
        and call.args[0].output["result"] == "public"
        for call in listener.kv.runner.record.call_args_list
    )
    assert task_b in listener.kv._active_tasks

    _emit_from_worker(
        event_bus,
        CrewKickoffCompletedEvent(
            crew_name="research", started_event_id="kickoff-a",
            source_fingerprint="shared-crew", output="must not be returned",
        ),
    )

    assert task_a not in listener.kv._active_tasks
    assert task_b in listener.kv._active_tasks
    boundaries = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value in {"task.end", "task.error"}
    ]
    assert [(step.task_id, step.kind.value) for step in boundaries] == [
        (task_a, "task.error")
    ]


def test_interleaved_kickoffs_keep_steps_and_completions_on_their_own_tasks(
    listener: Any, event_bus: Any,
) -> None:
    _emit_from_worker(
        event_bus,
        CrewKickoffStartedEvent(
            crew_name="research", event_id="kickoff-a", source_fingerprint="shared-crew"
        ),
    )
    _emit_from_worker(
        event_bus,
        CrewKickoffStartedEvent(
            crew_name="research", event_id="kickoff-b", source_fingerprint="shared-crew"
        ),
    )
    task_a, task_b = _task_starts(listener)
    assert task_a != task_b

    for kickoff_id, suffix in (("kickoff-a", "a"), ("kickoff-b", "b")):
        _emit_from_worker(
            event_bus,
            LLMCallStartedEvent(
                call_id=f"model-{suffix}", model=f"model-{suffix}",
                event_id=f"model-start-{suffix}", parent_event_id=kickoff_id,
                source_fingerprint="shared-crew",
            ),
            LLMCallCompletedEvent(
                call_id=f"model-{suffix}", response=f"model-output-{suffix}",
                started_event_id=f"model-start-{suffix}", parent_event_id=kickoff_id,
                source_fingerprint="shared-crew",
            ),
            ToolUsageStartedEvent(
                tool_name=f"search_{suffix}", event_id=f"tool-start-{suffix}",
                parent_event_id=kickoff_id, source_fingerprint="shared-crew",
            ),
            ToolUsageFinishedEvent(
                tool_name=f"search_{suffix}", output=f"tool-output-{suffix}",
                started_event_id=f"tool-start-{suffix}", parent_event_id=kickoff_id,
                source_fingerprint="shared-crew",
            ),
        )

    evaluated_calls = [
        call.args[0] for call in listener.kv.runner.evaluate.call_args_list
        if call.args[0].kind.value in {"step.model", "step.resource"}
    ]
    assert [(step.kind.value, step.step_name, step.task_id) for step in evaluated_calls] == [
        ("step.model", "model-a", task_a),
        ("step.resource", "search_a", task_a),
        ("step.model", "model-b", task_b),
        ("step.resource", "search_b", task_b),
    ]

    _emit_from_worker(
        event_bus,
        CrewKickoffCompletedEvent(
            crew_name="research", started_event_id="kickoff-a",
            source_fingerprint="shared-crew", output="answer-a",
        ),
    )
    assert task_b in listener.kv._active_tasks
    _emit_from_worker(
        event_bus,
        CrewKickoffCompletedEvent(
            crew_name="research", started_event_id="kickoff-b",
            source_fingerprint="shared-crew", output="answer-b",
        ),
    )

    outputs = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value == "step.message"
        and call.args[0].output and "result" in call.args[0].output
    ]
    assert [(step.task_id, step.output["result"]) for step in outputs] == [
        (task_a, "answer-a"), (task_b, "answer-b")
    ]
    boundaries = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value == "task.end"
    ]
    assert [step.task_id for step in boundaries] == [task_a, task_b]
    assert listener.kv._active_tasks == set()


def test_simultaneous_callbacks_keep_each_crew_runs_steps_and_boundaries_separate(
    listener: Any, event_bus: Any, monkeypatch: pytest.MonkeyPatch,
) -> None:
    rendezvous = Barrier(2, timeout=10)
    ready_to_publish = Barrier(2, timeout=10)
    original_task_start = listener.emit_task_start

    def start_then_publish_together(context: dict[str, Any], task_id: str | None = None) -> str:
        started = original_task_start(context, task_id=task_id)
        # Both callbacks have allocated tasks before either can publish its
        # run state. A shared slot loses one at this handoff.
        ready_to_publish.wait()
        return started

    monkeypatch.setattr(listener, "emit_task_start", start_then_publish_together)

    def run(suffix: str) -> None:
        kickoff_id = f"kickoff-{suffix}"
        rendezvous.wait()
        event_bus.emit(CrewKickoffStartedEvent(
            crew_name="research", event_id=kickoff_id,
            source_fingerprint="shared-crew", inputs={"request": suffix},
        ))
        rendezvous.wait()
        event_bus.emit(ToolUsageStartedEvent(
            tool_name=f"search_{suffix}", event_id=f"tool-{suffix}",
            parent_event_id=kickoff_id, source_fingerprint="shared-crew",
        ))
        # Both pending calls must exist before either completion removes one.
        rendezvous.wait()
        event_bus.emit(ToolUsageFinishedEvent(
            tool_name=f"search_{suffix}", started_event_id=f"tool-{suffix}",
            parent_event_id=kickoff_id, source_fingerprint="shared-crew", output=suffix,
        ))
        rendezvous.wait()
        event_bus.emit(CrewKickoffCompletedEvent(
            crew_name="research", started_event_id=kickoff_id,
            source_fingerprint="shared-crew", output=f"answer-{suffix}",
        ))

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(run, suffix) for suffix in ("a", "b")]
        for future in futures:
            future.result()

    input_steps = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value == "step.message"
        and call.args[0].input and "inputs" in call.args[0].input
    ]
    task_by_request = {
        step.input["inputs"]["request"]: step.task_id for step in input_steps
    }
    assert set(task_by_request) == {"a", "b"}
    assert task_by_request["a"] != task_by_request["b"]

    tool_steps = [
        call.args[0] for call in listener.kv.runner.evaluate.call_args_list
        if call.args[0].kind.value == "step.resource"
    ]
    assert len(tool_steps) == 2
    assert {step.step_name: step.task_id for step in tool_steps} == {
        "search_a": task_by_request["a"],
        "search_b": task_by_request["b"],
    }
    completed_tools = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value == "step.resource"
    ]
    assert len(completed_tools) == 2
    assert {
        step.step_name: (step.task_id, step.output["result"])
        for step in completed_tools
    } == {
        "search_a": (task_by_request["a"], "a"),
        "search_b": (task_by_request["b"], "b"),
    }
    boundaries = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].kind.value == "task.end"
    ]
    assert len(boundaries) == 2
    assert {step.task_id for step in boundaries} == set(task_by_request.values())
    assert listener.kv._active_tasks == set()


def test_unattributable_tool_call_is_blocked_without_using_another_runs_task(
    listener: Any, event_bus: Any, caplog: Any,
) -> None:
    _emit_from_worker(
        event_bus,
        CrewKickoffStartedEvent(
            crew_name="research", event_id="kickoff-b", source_fingerprint="shared-crew"
        ),
    )
    task_b = _task_starts(listener)[0]
    listener.kv.runner.evaluate.reset_mock()

    try:
        _emit_from_worker(
            event_bus,
            ToolUsageStartedEvent(tool_name="send_private_data", event_id="unknown-call"),
        )
    except HookAborted:
        pass
    else:
        raise AssertionError("a tool call without a run must be blocked")

    assert not any(
        call.args[0].task_id == task_b and call.args[0].kind.value == "step.resource"
        for call in listener.kv.runner.evaluate.call_args_list
    )
    assert task_b in listener.kv._active_tasks
    assert any(
        record.levelno >= logging.WARNING
        and ("unknown-call" in record.message or "send_private_data" in record.message)
        for record in caplog.records
    )
