"""A step the engine refuses is not recorded by the adapter.

``evaluate()`` raises ``ValueError`` when the step itself is refused: an
``action_id`` already used in the task, or a reserved ``kyvvu.`` meta key.
Nothing was evaluated, so the adapter must propagate without recording. It used
to fall into the generic failure path and record a ``failed`` step under the
FIRST step's id, attaching that step's evaluation to the second step's content.

A policy set that cannot be loaded (``PolicyLoadError``, also a ValueError) is
not a refusal of the step, and is still recorded as a failed evaluation.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from kyvvu_engine import KyvvuSettings

from kyvvu import FrameworkAdapter, Kyvvu, PolicyLoadError, TaskClosedError, TaskStateError
from kyvvu._task_context import _current_task_id


class _Adapter(FrameworkAdapter):
    template_name = "decorator"


@pytest.fixture(autouse=True)
def _clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def test_duplicate_action_id_propagates_and_records_nothing() -> None:
    kv = Kyvvu(agent_id="ag-1", settings=KyvvuSettings(policies=[], log_location="none"))
    adapter = _Adapter(kv)
    task_id = kv.start_task()
    recorded = MagicMock(wraps=kv.runner.record)
    kv.runner.record = recorded  # type: ignore[method-assign]

    ctx = {"kind": "step.model", "name": "chat", "task_id": task_id}
    adapter.emit_step(ctx, {"q": 1}, "run-1")
    recorded.reset_mock()
    with pytest.raises(ValueError, match="run-1"):
        adapter.emit_step(ctx, {"q": 2}, "run-1")
    recorded.assert_not_called()


def test_policy_load_failure_is_still_recorded_as_failed() -> None:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    runner = MagicMock()
    runner.evaluate.side_effect = PolicyLoadError("bad set")
    runner.is_task_closed.return_value = False
    kv._runner = runner
    adapter = _Adapter(kv)
    kv._active_tasks.add("t-1")
    with pytest.raises(PolicyLoadError):
        adapter.emit_step({"kind": "step.model", "name": "chat", "task_id": "t-1"}, None, "run-1")
    (call,) = runner.record.call_args_list
    assert call.args[0].output["status"] == "failed"
    assert call.args[0].output["error_type"] == "PolicyLoadError"


def test_other_evaluation_failure_is_still_recorded_as_failed() -> None:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    runner = MagicMock()
    runner.evaluate.side_effect = RuntimeError("engine broke")
    runner.is_task_closed.return_value = False
    kv._runner = runner
    adapter = _Adapter(kv)
    kv._active_tasks.add("t-1")
    with pytest.raises(RuntimeError):
        adapter.emit_step({"kind": "step.model", "name": "chat", "task_id": "t-1"}, None, "run-1")
    assert runner.record.call_args.args[0].output["status"] == "failed"


@pytest.mark.parametrize("error", [TaskStateError("not open"), TaskClosedError("closed")])
def test_a_task_state_refusal_propagates_and_records_nothing(error: Exception) -> None:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    runner = MagicMock()
    runner.evaluate.side_effect = error
    kv._runner = runner
    adapter = _Adapter(kv)
    kv._active_tasks.add("t-1")
    with pytest.raises(TaskStateError):
        adapter.emit_step({"kind": "step.model", "name": "chat", "task_id": "t-1"}, None, "run-1")
    runner.record.assert_not_called()
