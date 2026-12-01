"""Tests for cross-async-context task management and concurrent tasks.

Simulates web-based agents where start_task() runs in one HTTP handler
and @kv.step runs in a different handler (different async context).
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult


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


class TestCrossContextResume:
    """Task started in one context requires selection in another context."""

    def test_step_in_new_context_requires_resume_before_running(self):
        """A decorated step cannot use another context's task implicitly."""
        kv = _make_kv()
        kv.start_task("task-001")

        # Simulate new request: clear ContextVar, instance state survives
        _current_task_id.set(None)

        @kv.step(ActionKind.step_model)
        def chat() -> str:
            return "hello"

        with pytest.raises(KyvvuConfigError, match="resume_task"):
            chat()
        assert not any(
            call.args[0].kind == ActionKind.step_model
            for call in kv.runner.evaluate.call_args_list
        )

        kv.resume_task("task-001")
        result = chat()
        assert result == "hello"

        calls = [c for c in kv.runner.evaluate.call_args_list
                 if c[0][0].kind == ActionKind.step_model]
        assert len(calls) == 1
        intended: Behavior = calls[0][0][0]
        assert intended.task_id == "task-001"

    def test_end_task_from_new_context_requires_resume(self):
        kv = _make_kv()
        kv.start_task("task-002")
        _current_task_id.set(None)
        with pytest.raises(KyvvuConfigError, match="resume_task"):
            kv.end_task()
        assert "task-002" in kv._active_tasks
        kv.resume_task("task-002")
        kv.end_task()
        assert "task-002" not in kv._active_tasks
        assert _current_task_id.get() is None

    def test_error_task_from_new_context_requires_resume(self):
        kv = _make_kv()
        kv.start_task("task-003")
        _current_task_id.set(None)
        with pytest.raises(KyvvuConfigError, match="resume_task"):
            kv.error_task(error=RuntimeError("boom"))
        assert "task-003" in kv._active_tasks
        kv.resume_task("task-003")
        kv.error_task(error=RuntimeError("boom"))
        assert "task-003" not in kv._active_tasks


class TestConcurrentTasks:
    """Multiple tasks can be active simultaneously."""

    def test_two_start_tasks_both_succeed(self):
        kv = _make_kv()
        t1 = kv.start_task("t1")
        _current_task_id.set(None)  # simulate new context
        t2 = kv.start_task("t2")
        assert t1 == "t1"
        assert t2 == "t2"
        assert kv._active_tasks == {"t1", "t2"}

    def test_end_one_leaves_other_active(self):
        kv = _make_kv()
        kv.start_task("t1")
        _current_task_id.set(None)
        kv.start_task("t2")
        _current_task_id.set(None)

        kv.end_task("t1")
        assert "t1" not in kv._active_tasks
        assert "t2" in kv._active_tasks

    def test_two_active_no_contextvar_returns_none(self):
        """With two active tasks and empty ContextVar, _get_active_task_id returns None."""
        kv = _make_kv()
        kv.start_task("t1")
        _current_task_id.set(None)
        kv.start_task("t2")
        _current_task_id.set(None)

        assert kv.current_task_id is None

    def test_one_active_no_contextvar_requires_explicit_resume(self):
        """A lone task stays unselected until resume_task names it."""
        kv = _make_kv()
        kv.start_task("t1")
        _current_task_id.set(None)

        assert kv.current_task_id is None
        assert _current_task_id.get() is None
        kv.resume_task("t1")
        assert kv.current_task_id == "t1"


class TestResumeTask:
    """resume_task() sets ContextVar for a known active task."""

    def test_resume_active_task(self):
        kv = _make_kv()
        kv.start_task("t1")
        _current_task_id.set(None)

        kv.resume_task("t1")
        assert _current_task_id.get() == "t1"

    def test_resume_inactive_task_raises(self):
        kv = _make_kv()
        with pytest.raises(KyvvuConfigError, match="not active"):
            kv.resume_task("nonexistent")


class TestCurrentTaskIdProperty:
    """current_task_id property delegates to _get_active_task_id."""

    def test_returns_active_task(self):
        kv = _make_kv()
        kv.start_task("t1")
        assert kv.current_task_id == "t1"

    def test_returns_none_when_no_task(self):
        kv = _make_kv()
        assert kv.current_task_id is None


class TestInstanceStateCleared:

    def test_end_task_clears_from_set(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.end_task()
        assert "t1" not in kv._active_tasks
        assert _current_task_id.get() is None

    def test_error_task_clears_from_set(self):
        kv = _make_kv()
        kv.start_task("t2")
        kv.error_task(error=RuntimeError("err"))
        assert "t2" not in kv._active_tasks
        assert _current_task_id.get() is None


class TestBlockedRollbackClearsBoth:

    def test_blocked_rollback(self):
        from kyvvu_engine.schemas import PolicyResult

        from kyvvu.exceptions import KyvvuBlockedError

        kv = _make_kv()
        kv.runner.evaluate.side_effect = KyvvuBlockedError(
            EvalResult(
                action=Action.block, risk_score=1.0,
                policies=[PolicyResult(
                    policy_id=1, name="block", severity="critical",
                    violated=True,
                )],
            ),
            step_name="task.start",
        )

        with pytest.raises(KyvvuBlockedError):
            kv.start_task()

        assert len(kv._active_tasks) == 0
        assert _current_task_id.get() is None
