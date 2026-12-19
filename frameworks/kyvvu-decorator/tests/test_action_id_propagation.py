"""decorator integration steps return the evaluation's action ID with their outcome."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, Verb


@pytest.fixture(autouse=True)
def clear_task_context() -> None:
    _current_task_id.set(None)
    yield  # type: ignore[misc]
    _current_task_id.set(None)


def _kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    runner = MagicMock()
    runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="task-marker")
    kv._runner = runner
    kv.start_task("task-1")
    runner.reset_mock()
    return kv


class TestSdkActionIdPropagation:
    def test_sync_decorated_step_records_its_evaluation_id(self) -> None:
        kv = _kv()
        kv.runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="sync-42")

        @kv.step(ActionKind.step_resource, Verb.GET)
        def read() -> str:
            return "ok"

        assert read() == "ok"
        evaluated = kv.runner.evaluate.call_args.args[0]
        recorded = kv.runner.record.call_args.args[0]
        assert evaluated.task_id == recorded.task_id
        assert recorded.action_id == "sync-42"

    def test_async_decorated_step_records_its_evaluation_id(self) -> None:
        kv = _kv()
        kv.runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="async-42")

        @kv.step(ActionKind.step_model)
        async def call_model() -> str:
            return "ok"

        assert asyncio.run(call_model()) == "ok"
        recorded = kv.runner.record.call_args.args[0]
        assert recorded.action_id == "async-42"

    @pytest.mark.parametrize("is_async", [False, True], ids=["sync", "async"])
    def test_failed_decorated_step_records_its_evaluation_id(self, is_async: bool) -> None:
        kv = _kv()
        kv.runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="failed-42")

        if is_async:
            @kv.step(ActionKind.step_resource, Verb.GET)
            async def read_async() -> str:
                raise RuntimeError("read failed")

            with pytest.raises(RuntimeError, match="read failed"):
                asyncio.run(read_async())
        else:
            @kv.step(ActionKind.step_resource, Verb.GET)
            def read_sync() -> str:
                raise RuntimeError("read failed")

            with pytest.raises(RuntimeError, match="read failed"):
                read_sync()

        recorded = kv.runner.record.call_args.args[0]
        assert recorded.output["status"] == "failed"
        assert recorded.action_id == "failed-42"

    def test_add_step_records_its_evaluation_id(self) -> None:
        kv = _kv()
        kv.runner.evaluate.return_value = SimpleNamespace(action=Action.allow, action_id="manual-42")

        kv.add_step(ActionKind.step_exec, step_name="manual", output={"status": "success"})

        recorded = kv.runner.record.call_args.args[0]
        assert recorded.action_id == "manual-42"

    def test_blocked_step_is_left_to_the_engine_to_record(self) -> None:
        """The engine records the block under the result's action_id (D1).

        ``tests/test_block_recorded_once.py`` checks the id with a real runner.
        """
        kv = _kv()
        blocked = SimpleNamespace(
            action=Action.block,
            action_id="denied-42",
            risk_score=1.0,
            policies=[],
        )
        kv.runner.evaluate.side_effect = KyvvuBlockedError(blocked, step_name="read")

        @kv.step(ActionKind.step_resource, Verb.GET)
        def read() -> str:
            return "should not run"

        with pytest.raises(KyvvuBlockedError):
            read()

        assert not any(
            (c.args[0].output or {}).get("status") == "blocked"
            for c in kv.runner.record.call_args_list
        )
