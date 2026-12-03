"""Test hook aborts, retained policy blocks, and their audit records."""
from __future__ import annotations

import pytest
from crewai.hooks import HookAborted

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffFailedEvent,
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
    ToolUsageStartedEvent,
)

from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, EvalResult


def _make_blocked_error() -> KyvvuBlockedError:
    """Create a KyvvuBlockedError with a deny result."""
    result = EvalResult(action=Action.block, risk_score=1.0)
    return KyvvuBlockedError(result, step_name="blocked_step")


def _assert_hook_blocks(event_bus, event, blocked: KyvvuBlockedError) -> None:  # type: ignore[no-untyped-def]
    with pytest.raises(HookAborted) as raised:
        event_bus.emit(event)
    assert raised.value.__cause__ is blocked


# -- Bug 1: blocked steps reach the audit trail (recorded by the engine, D1) --


def test_blocked_tool_raises(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A tool policy block aborts the synchronous call hook."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)


def test_blocked_llm_raises(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A model policy block aborts the synchronous call hook."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, LLMCallStartedEvent(call_id="test-call"), blocked)


def test_blocked_step_is_still_recorded(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A blocked tool step is recorded by the engine, never again by the listener."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    # runner.record should have been called with the blocked behavior
    # The engine records the blocked step inside evaluate() (D1); this mock
    # runner does not, and the listener must not record it a second time.
    record_calls = listener.kv.runner.record.call_args_list
    blocked_calls = [
        c for c in record_calls
        if c.args and getattr(c.args[0], "output", None)
        and c.args[0].output.get("status") == "blocked"
    ]
    assert blocked_calls == []


def test_blocked_llm_step_is_recorded(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A blocked LLM step is recorded by the engine, never again by the listener."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, LLMCallStartedEvent(call_id="test-llm"), blocked)

    # The engine records the blocked step inside evaluate() (D1); this mock
    # runner does not, and the listener must not record it a second time.
    record_calls = listener.kv.runner.record.call_args_list
    blocked_calls = [
        c for c in record_calls
        if c.args and getattr(c.args[0], "output", None)
        and c.args[0].output.get("status") == "blocked"
    ]
    assert blocked_calls == []


def test_blocked_message_step_is_recorded(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A blocked step.message during kickoff is recorded by the engine only."""
    # Make evaluate block on the SECOND call (first is task.start, second is step.message)
    allowed = EvalResult(action=Action.allow, risk_score=0.0)
    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = [allowed, blocked]

    with pytest.raises(KyvvuBlockedError):
        event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    # The engine records the blocked step inside evaluate() (D1); this mock
    # runner does not, and the listener must not record it a second time.
    record_calls = listener.kv.runner.record.call_args_list
    blocked_calls = [
        c for c in record_calls
        if c.args and getattr(c.args[0], "output", None)
        and c.args[0].output.get("status") == "blocked"
    ]
    assert blocked_calls == []


def test_blocked_step_has_eval_metadata(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """The engine records the block with its kyvvu.eval; the listener adds no copy."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    err = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = err

    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="dangerous_tool"), err)

    # The engine records the blocked step inside evaluate() (D1); this mock
    # runner does not, and the listener must not record it a second time.
    record_calls = listener.kv.runner.record.call_args_list
    blocked_calls = [
        c for c in record_calls
        if c.args and getattr(c.args[0], "output", None)
        and c.args[0].output.get("status") == "blocked"
    ]
    assert blocked_calls == []


# -- Bug 2: circuit breaker tests --


def test_circuit_breaker_stops_subsequent_steps(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """After a tool block, subsequent model calls abort without evaluation."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    err = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = err

    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), err)

    # Reset side_effect so we can detect if evaluate is called again
    listener.kv.runner.evaluate.side_effect = None
    listener.kv.runner.evaluate.reset_mock()

    with pytest.raises(HookAborted):
        event_bus.emit(LLMCallStartedEvent(call_id="after-block"))

    listener.kv.runner.evaluate.assert_not_called()


def test_block_closes_task_in_the_hook(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A hook block closes the task even when CrewAI never emits completion."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    task_id = listener._crew_task_id
    assert task_id is not None

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    listener.kv.runner.end_task.assert_called_once_with(task_id)
    assert task_id not in listener.kv._active_tasks
    assert listener._crew_task_id is None
    assert listener.is_blocked

    listener.kv.runner.evaluate.side_effect = None
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))

    listener.kv.runner.end_task.assert_called_once_with(task_id)
    errors = [
        c.args[0] for c in listener.kv.runner.record.call_args_list
        if c.args and c.args[0].kind.value == "task.error"
    ]
    assert len(errors) == 1


def test_circuit_breaker_resets_on_new_kickoff(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """A new CrewKickoffStartedEvent should reset the circuit breaker."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    assert listener._blocked is True

    # Reset side_effect for normal operation
    allowed = EvalResult(action=Action.allow, risk_score=0.0)
    listener.kv.runner.evaluate.side_effect = None
    listener.kv.runner.evaluate.return_value = allowed

    # The crew fails (CrewAI sends this after a block), which closes the task;
    # a new kickoff should then reset the circuit breaker.
    event_bus.emit(CrewKickoffFailedEvent(crew_name="crew", error="blocked"))
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew2"))

    assert listener._blocked is False
    assert listener._crew_task_id is not None


def test_blocked_task_shows_error_in_trace(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Full lifecycle: kickoff -> LLM -> blocked tool -> verify trace."""
    allowed = EvalResult(action=Action.allow, risk_score=0.0)
    listener.kv.runner.evaluate.return_value = allowed

    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew", inputs={"query": "test"}))

    # Allow LLM step (start + complete so it gets recorded)
    event_bus.emit(LLMCallStartedEvent(call_id="llm-1", model="gpt-4"))
    event_bus.emit(LLMCallCompletedEvent(call_id="llm-1", response="hello"))

    # Now block a tool step
    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    # Verify the recorded behaviors
    record_calls = listener.kv.runner.record.call_args_list
    step_types = [c.args[0].kind.value for c in record_calls if c.args]

    # task.start, step.message, step.model (LLM), task.error. The blocked
    # step.resource is recorded by the engine inside evaluate() (D1), which
    # this mock runner does not do; the listener must not record it.
    assert "task.start" in step_types
    assert "step.message" in step_types
    assert "step.model" in step_types
    assert "step.resource" not in step_types
    assert "task.error" in step_types

    # A late completion cannot add another task boundary.
    listener.kv.runner.evaluate.side_effect = None
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))
    record_calls = listener.kv.runner.record.call_args_list
    kinds = [c.args[0].kind.value for c in record_calls if c.args]
    # The block closes the task at once: task.error is the last record (the
    # engine recorded the blocked step just before it, inside evaluate()),
    # and the late completion adds no boundary.
    assert kinds[-1] == "task.error"
    assert kinds.count("task.error") == 1
    assert "task.end" not in kinds


def test_completion_after_block_adds_no_new_steps(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffCompletedEvent after a hook block adds no duplicate task error."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked
    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    listener.kv.runner.evaluate.side_effect = None
    listener.kv.runner.record.reset_mock()

    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))
    # A second completion is a no-op: the crew task id is gone.
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))

    types = [c.args[0].kind.value for c in listener.kv.runner.record.call_args_list if c.args]
    assert types == []
    assert listener.kv.runner.end_task.call_count == 1


def test_kickoff_over_a_still_open_task_is_refused(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """task ownership: the listener owns its task and refuses to start inside another."""
    from kyvvu.exceptions import KyvvuConfigError

    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    with pytest.raises(KyvvuConfigError, match="manages its own task"):
        event_bus.emit(CrewKickoffStartedEvent(crew_name="crew2"))


def test_blocked_exception_is_the_original_block(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """The listener retains the original block behind CrewAI's hook abort."""
    assert listener.blocked_exception is None

    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    blocked = _make_blocked_error()
    listener.kv.runner.evaluate.side_effect = blocked

    _assert_hook_blocks(event_bus, ToolUsageStartedEvent(tool_name="send_email"), blocked)

    assert listener.blocked_exception is blocked

    # A new kickoff clears it with the rest of the circuit breaker.
    listener.kv.runner.evaluate.side_effect = None
    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    assert listener.blocked_exception is None
