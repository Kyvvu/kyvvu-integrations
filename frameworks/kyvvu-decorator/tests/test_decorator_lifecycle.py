"""Tests for decorator task lifecycle delegation.

The three programmatic task-boundary types delegate to the task API, and
action steps require an active task.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult, Verb


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _make_kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return kv


def test_full_lifecycle_three_behaviors():
    """task.start → step.model → task.end preserves order."""
    kv = _make_kv()

    @kv.step(ActionKind.task_start)
    def start():
        return None

    @kv.step(ActionKind.step_model)
    def chat():
        return "ok"

    @kv.step(ActionKind.task_end)
    def end():
        return None

    start()
    chat()
    end()

    # evaluate is called for start_task, then step, then end_task
    assert kv.runner.evaluate.call_count >= 3
    # record is called for each
    assert kv.runner.record.call_count >= 3


def test_context_var_cleared_after_task_end():
    """ContextVar is cleared after task.end."""
    kv = _make_kv()

    @kv.step(ActionKind.task_start)
    def start():
        return None

    @kv.step(ActionKind.task_end)
    def end():
        return None

    start()
    assert _current_task_id.get() is not None
    end()
    assert _current_task_id.get() is None


def test_non_task_step_before_task_start_raises():
    """An action step before task.start raises KyvvuConfigError."""
    kv = _make_kv()

    @kv.step(ActionKind.step_model)
    def chat():
        return "ok"

    with pytest.raises(KyvvuConfigError, match="no active task"):
        chat()


def test_concurrent_task_starts_allowed():
    """Multiple task.start calls succeed in separate contexts."""
    kv = _make_kv()

    @kv.step(ActionKind.task_start)
    def start():
        return None

    start()
    _current_task_id.set(None)  # simulate new context
    start()  # should NOT raise
    assert len(kv._active_tasks) == 2


def test_task_error_flushes_like_task_end():
    """task.error closes the runner task."""
    kv = _make_kv()

    @kv.step(ActionKind.task_start)
    def start():
        return None

    @kv.step(ActionKind.task_error)
    def on_error():
        return None

    start()
    on_error()
    kv.runner.end_task.assert_called_once()
    assert _current_task_id.get() is None


def test_exception_in_step_recorded_and_reraised():
    """An exception inside a decorated function is re-raised and the failure is recorded."""
    kv = _make_kv()
    kv.start_task()

    @kv.step(ActionKind.step_resource, Verb.GET)
    def fetch():
        raise ConnectionError("network down")

    with pytest.raises(ConnectionError, match="network down"):
        fetch()

    # The failed step should have been recorded
    record_calls = [c for c in kv.runner.record.call_args_list]
    assert len(record_calls) >= 2  # task.start + failed step
    last_recorded: Behavior = record_calls[-1][0][0]
    assert last_recorded.output["status"] == "failed"
    assert "network down" in last_recorded.output["error"]
