"""Tests for async @kv.step decorator support."""
from __future__ import annotations

import asyncio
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


def _make_kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return kv


def _make_kv_blocked() -> Kyvvu:
    kv = _make_kv()
    kv.runner.evaluate.side_effect = KyvvuBlockedError(
        EvalResult(
            action=Action.block, risk_score=1.0,
            policies=[PolicyResult(policy_id=1, name="block", severity="critical", violated=True)],
        ),
        step_name="test",
    )
    return kv


class TestAsyncStep:

    def test_async_step_without_result_capture_still_records_completion(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.step_model, capture_output=False)
        async def call_llm() -> str:
            return "private response"

        assert asyncio.run(call_llm()) == "private response"
        completed: Behavior = kv.runner.record.call_args.args[0]
        assert completed.output["status"] == "success"
        assert completed.output["execution_time_seconds"] >= 0.0
        assert "result" not in completed.output

    def test_async_step_executes_and_records(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.step_model)
        async def call_llm(prompt: str) -> str:
            return f"response to {prompt}"

        result = asyncio.run(call_llm("hello"))
        assert result == "response to hello"
        kv.runner.evaluate.assert_called_once()
        kv.runner.record.assert_called_once()

    def test_async_step_blocked_raises(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.evaluate.side_effect = KyvvuBlockedError(
            EvalResult(action=Action.block, risk_score=1.0,
                       policies=[PolicyResult(policy_id=1, name="b", severity="critical", violated=True)]),
            step_name="t",
        )
        executed = False

        @kv.step(ActionKind.step_model)
        async def call_llm(prompt: str) -> str:
            nonlocal executed
            executed = True
            return "should not reach"

        with pytest.raises(KyvvuBlockedError):
            asyncio.run(call_llm("hello"))
        assert not executed

    def test_async_step_exception_records_failure(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.step_model)
        async def call_llm(prompt: str) -> str:
            raise ValueError("LLM error")

        with pytest.raises(ValueError, match="LLM error"):
            asyncio.run(call_llm("hello"))

        # Failed step should be recorded
        assert kv.runner.record.called
        recorded: Behavior = kv.runner.record.call_args[0][0]
        assert recorded.output["status"] == "failed"
        assert "LLM error" in recorded.output["error"]


class TestSyncStillWorks:

    def test_sync_step_unaffected(self):
        kv = _make_kv()
        kv.start_task()
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.step_model)
        def call_llm(prompt: str) -> str:
            return f"sync response to {prompt}"

        result = call_llm("hello")
        assert result == "sync response to hello"
        kv.runner.evaluate.assert_called_once()


class TestAsyncTaskLifecycle:

    def test_async_task_start(self):
        kv = _make_kv()

        @kv.step(ActionKind.task_start)
        async def start() -> str:
            return "started"

        result = asyncio.run(start())
        assert result == "started"
        assert len(kv._active_tasks) == 1

    def test_async_task_end(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.task_end)
        async def finish() -> str:
            return "finished"

        result = asyncio.run(finish())
        assert result == "finished"
        assert "t1" not in kv._active_tasks

    def test_async_task_error(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.runner.reset_mock()
        kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        @kv.step(ActionKind.task_error)
        async def on_error() -> str:
            return "errored"

        result = asyncio.run(on_error())
        assert result == "errored"
        assert "t1" not in kv._active_tasks
