"""Tests for the programmatic task API: start_task, end_task, error_task."""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult, PolicyResult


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


class TestStartTask:

    def test_returns_task_id_and_sets_context(self):
        kv = _make_kv()
        tid = kv.start_task()
        assert tid is not None
        assert _current_task_id.get() == tid

    def test_custom_task_id(self):
        kv = _make_kv()
        tid = kv.start_task("my-task-001")
        assert tid == "my-task-001"
        assert _current_task_id.get() == "my-task-001"

    def test_emits_behavior_via_runner(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.evaluate.assert_called_once()
        kv.runner.record.assert_called_once()
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.kind == ActionKind.task_start

    def test_blocked_rolls_back_context_var(self):
        kv = _make_kv()
        kv.runner.evaluate.side_effect = KyvvuBlockedError(
            EvalResult(
                action=Action.block, risk_score=1.0,
                policies=[PolicyResult(
                    policy_id=1, name="block-task", severity="critical",
                    violated=True,
                )],
            ),
            step_name="task.start",
        )
        with pytest.raises(KyvvuBlockedError):
            kv.start_task()
        assert _current_task_id.get() is None, "ContextVar must be rolled back"

    def test_missing_agent_id_raises(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a")
        kv._runner = MagicMock()
        with pytest.raises(KyvvuConfigError, match="no agent_id"):
            kv.start_task()


class TestEndTask:

    def test_closes_active_task(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.end_task()
        assert _current_task_id.get() is None
        kv.runner.end_task.assert_called_once_with("t1")

    def test_explicit_task_id(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.end_task("t1")
        kv.runner.end_task.assert_called_once_with("t1")

    def test_emits_behavior(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.end_task()
        kv.runner.evaluate.assert_called_once()
        kv.runner.record.assert_called_once()
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.kind == ActionKind.task_end

    def test_no_active_task_raises(self):
        kv = _make_kv()
        with pytest.raises(KyvvuConfigError, match="no active task"):
            kv.end_task()


class TestErrorTask:

    def test_emits_task_error_and_flushes(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.runner.reset_mock()
        kv.error_task(error=RuntimeError("boom"))
        kv.runner.evaluate.assert_called_once()
        kv.runner.record.assert_called_once()
        kv.runner.end_task.assert_called_once_with("t1")
        assert _current_task_id.get() is None

        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.kind == ActionKind.task_error
        assert intended.properties.get("error") == "boom"
        assert intended.properties.get("error_type") == "RuntimeError"

    def test_error_task_without_error_arg(self):
        kv = _make_kv()
        kv.start_task()
        kv.error_task()
        assert _current_task_id.get() is None


class TestTemplateMatchedTaskBehaviors:

    def test_start_task_with_context_uses_template(self):
        """start_task with context= produces template-matched Behavior."""
        kv = _make_kv()
        kv.start_task(context={
            "name": "run_support_agent",
            "kwargs": {"description": "Handle ticket", "task_name": "support"},
        })
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.step_name == "run_support_agent"
        assert not {"name", "description"} & intended.properties.get("task", {}).keys()
        assert intended.properties["agent"]["environment"] == "production"

    def test_start_task_with_properties_override(self):
        """Caller properties merge on top of template defaults."""
        kv = _make_kv()
        kv.start_task(
            context={"name": "run_agent"},
            properties={"custom_key": "custom_value"},
        )
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.properties.get("custom_key") == "custom_value"

    def test_start_task_with_meta(self):
        """meta is passed through to the Behavior."""
        kv = _make_kv()
        kv.start_task(meta={"parent_task_id": "parent-001"})
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.meta == {"parent_task_id": "parent-001"}

    def test_end_task_with_context(self):
        """end_task with context= produces template-matched Behavior."""
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv.end_task(context={"name": "cleanup"})
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.step_name == "cleanup"

    def test_error_task_with_context(self):
        """error_task with context= produces template-matched Behavior."""
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv.error_task(error=RuntimeError("boom"), context={"name": "on_crash"})
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.step_name == "on_crash"
        assert intended.properties.get("error") == "boom"

    def test_decorator_task_start_passes_context(self):
        """@kv.step(ActionKind.task_start) passes function context."""
        kv = _make_kv()

        @kv.step(ActionKind.task_start)
        def start_my_agent(description: str = "do things"):
            return None

        start_my_agent(description="process tickets")
        intended: Behavior = kv.runner.evaluate.call_args[0][0]
        assert intended.step_name == "start_my_agent"
        assert not {"name", "description"} & intended.properties.get("task", {}).keys()
        assert intended.properties["agent"]["environment"] == "production"


class TestDecoratorEquivalence:

    def test_decorator_task_start_matches_programmatic(self):
        """The task-boundary decorator and start_task() emit the same Behavior."""
        kv1 = _make_kv()

        # Programmatic
        kv1.start_task("t1")
        prog_intended: Behavior = kv1.runner.evaluate.call_args[0][0]

        # Clean up ContextVar before decorator test
        _current_task_id.set(None)

        kv2 = _make_kv()

        @kv2.step(ActionKind.task_start)
        def start():
            return None

        start()
        dec_intended: Behavior = kv2.runner.evaluate.call_args[0][0]

        assert prog_intended.kind == dec_intended.kind
        assert not hasattr(prog_intended, "granularity")
