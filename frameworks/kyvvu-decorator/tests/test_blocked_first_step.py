"""Tests for blocked first step audit trail flush.

When task.start is blocked by a policy, the decorator integration must:
1. Record the blocked task.start behavior
2. Record a task.error behavior
3. Flush the batch via runner.end_task()
4. Re-raise KyvvuBlockedError to the caller
5. Clean up task state (_active_tasks, _current_task_id)
"""
from __future__ import annotations

from kyvvu_integration_tests.engine_source import engine_source

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult, PolicyResult


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _blocked_eval_result() -> EvalResult:
    return EvalResult(
        action=Action.block,
        risk_score=1.0,
        policies=[
            PolicyResult(
                policy_id=1,
                name="block-task-start",
                severity="critical",
                violated=True,
            ),
        ],
    )


def _make_kv(*, block_start: bool = False) -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    if block_start:
        mock_runner.evaluate.side_effect = KyvvuBlockedError(
            _blocked_eval_result(), step_name="task.start"
        )
    else:
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return kv


class TestBlockedFirstStepFlush:
    """Test 1: Blocked task.start flushes audit trail."""

    def test_blocked_first_step_flushes_audit_trail(self):
        """Runner.record is called twice (task.start + task.error), then end_task flushes."""
        kv = _make_kv(block_start=True)

        with pytest.raises(KyvvuBlockedError):
            kv.start_task("t1")

        # record called twice: blocked task.start + task.error
        assert kv.runner.record.call_count == 2

        # First record: blocked task.start
        first_behavior: Behavior = kv.runner.record.call_args_list[0][0][0]
        assert first_behavior.kind == ActionKind.task_start
        # A task-boundary marker carries no output; kind conveys lifecycle state.
        assert first_behavior.output is None
        assert "status" not in first_behavior.properties.get("task", {})

        # Second record: task.error
        second_behavior: Behavior = kv.runner.record.call_args_list[1][0][0]
        assert second_behavior.kind == ActionKind.task_error
        assert second_behavior.output is None
        assert second_behavior.properties["task"]["error_type"] == "blocked"
        assert "status" not in second_behavior.properties["task"]

        # end_task called to flush the batch
        kv.runner.end_task.assert_called_once_with("t1")

    def test_blocked_task_start_retains_the_pinned_aag_version(self):
        pin = engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag/pin.json"
        expected = json.loads(pin.read_text())["version"]
        kv = _make_kv(block_start=True)

        with pytest.raises(KyvvuBlockedError):
            kv.start_task("blocked-task")

        start: Behavior = kv.runner.record.call_args_list[0][0][0]
        error: Behavior = kv.runner.record.call_args_list[1][0][0]
        assert start.kind == ActionKind.task_start
        assert start.model_dump(mode="json")["aag_version"] == expected
        assert error.kind == ActionKind.task_error
        assert error.model_dump(mode="json")["aag_version"] is None


class TestBlockedFirstStepRaises:
    """Test 2: KyvvuBlockedError is always re-raised."""

    def test_blocked_first_step_still_raises(self):
        """start_task() must re-raise KyvvuBlockedError to the caller."""
        kv = _make_kv(block_start=True)

        with pytest.raises(KyvvuBlockedError, match="block-task-start"):
            kv.start_task()


class TestBlockedFirstStepCleanup:
    """Test 3: Task state is cleaned up after blocked start."""

    def test_blocked_first_step_cleans_up_task(self):
        """After blocked start, task_id is removed from active set and ContextVar is None."""
        kv = _make_kv(block_start=True)

        with pytest.raises(KyvvuBlockedError):
            kv.start_task("t1")

        assert "t1" not in kv._active_tasks
        assert _current_task_id.get() is None


class TestSubsequentStepBlockRegression:
    """Test 4: Subsequent-step block still works (regression guard)."""

    def test_subsequent_step_block_still_works(self):
        """error_task() after a subsequent step block still flushes correctly."""
        kv = _make_kv(block_start=False)
        tid = kv.start_task("t1")
        assert tid == "t1"

        # Simulate a blocked subsequent step by calling error_task
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        exc = KyvvuBlockedError(_blocked_eval_result(), step_name="run_script")
        kv.error_task(error=exc)

        # error_task should evaluate + record + end_task
        kv.runner.evaluate.assert_called_once()
        kv.runner.record.assert_called_once()
        kv.runner.end_task.assert_called_once_with("t1")
        assert "t1" not in kv._active_tasks
        assert _current_task_id.get() is None


class TestNormalStartUnaffected:
    """Test 5: Normal start_task works as before (regression guard)."""

    def test_normal_start_task_unaffected(self):
        """start_task with no blocking policies returns task_id normally."""
        kv = _make_kv(block_start=False)
        tid = kv.start_task("t1")

        assert tid == "t1"
        assert "t1" in kv._active_tasks
        assert _current_task_id.get() == "t1"

        # Only one record call (the successful task.start)
        kv.runner.record.assert_called_once()
        recorded: Behavior = kv.runner.record.call_args[0][0]
        assert recorded.kind == ActionKind.task_start
        assert recorded.output is None
        assert "status" not in recorded.properties.get("task", {})

        # end_task NOT called (task is still in progress)
        kv.runner.end_task.assert_not_called()


class TestFlushFailureDoesntSuppressError:
    """Test 6: Flush failure doesn't suppress KyvvuBlockedError."""

    def test_flush_failure_doesnt_suppress_blocked_error(self):
        """If runner.record raises during flush, KyvvuBlockedError is still raised."""
        kv = _make_kv(block_start=True)
        # Make record raise to simulate flush failure
        kv.runner.record.side_effect = RuntimeError("flush failed")

        with pytest.raises(KyvvuBlockedError, match="block-task-start"):
            kv.start_task()

        # Task state still cleaned up
        assert _current_task_id.get() is None

    def test_end_task_failure_doesnt_suppress_blocked_error(self):
        """If runner.end_task raises during flush, KyvvuBlockedError is still raised."""
        kv = _make_kv(block_start=True)
        kv.runner.end_task.side_effect = RuntimeError("end_task failed")

        with pytest.raises(KyvvuBlockedError, match="block-task-start"):
            kv.start_task()

        # Records were attempted before end_task failed
        assert kv.runner.record.call_count == 2
        assert _current_task_id.get() is None
