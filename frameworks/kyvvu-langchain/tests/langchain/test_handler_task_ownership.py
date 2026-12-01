"""The handler owns the task it opens (#584).

It refuses to start inside a task someone else opened, closes only its own, and
notices when user code ended it mid-chain.
"""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler


@pytest.fixture(autouse=True)
def _clear() -> None:
    _current_task_id.set(None)


def _kv() -> Kyvvu:
    kv = Kyvvu(api_key="k", agent_id="ag-1")
    kv._runner = MagicMock()
    return kv


def _markers(kv: Kyvvu, kind: str) -> list[str]:
    return [
        c.args[0].task_id
        for c in kv._runner.record.call_args_list
        if c.args[0].kind.value == kind
    ]


def test_explicit_task_then_chain_raises_with_guidance() -> None:
    kv = _kv()
    explicit = kv.start_task()
    handler = KyvvuLangChainHandler(kv)
    with pytest.raises(KyvvuConfigError) as exc:
        handler.on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    message = str(exc.value)
    assert "manages its own task" in message
    assert "kv.start_task()" in message
    assert "kv.end_task()" in message  # a block leaves the task open
    assert explicit in kv._active_tasks  # the user's task is untouched
    assert _markers(kv, "task.start") == [explicit]


def test_refused_chain_does_not_close_the_users_task() -> None:
    kv = _kv()
    explicit = kv.start_task()
    handler = KyvvuLangChainHandler(kv)
    run = uuid4()
    with pytest.raises(KyvvuConfigError):
        handler.on_chain_start({"name": "Agent"}, {}, run_id=run)
    handler.on_chain_end({}, run_id=run)
    assert _markers(kv, "task.end") == []
    kv._runner.end_task.assert_not_called()
    assert explicit in kv._active_tasks


def test_two_concurrent_top_level_chains_in_one_context_raise() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv)
    handler.on_chain_start({"name": "a"}, {}, run_id=uuid4())
    with pytest.raises(KyvvuConfigError, match="manages its own task"):
        handler.on_chain_start({"name": "b"}, {}, run_id=uuid4())


def test_a_second_chain_after_the_first_ends_is_fine() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv)
    first, second = uuid4(), uuid4()
    handler.on_chain_start({"name": "a"}, {}, run_id=first)
    handler.on_chain_end({}, run_id=first)
    handler.on_chain_start({"name": "b"}, {}, run_id=second)
    handler.on_chain_end({}, run_id=second)
    assert _markers(kv, "task.end") == [str(first), str(second)]


def test_nested_chains_open_no_task() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv)
    outer, inner = uuid4(), uuid4()
    handler.on_chain_start({"name": "o"}, {}, run_id=outer)
    handler.on_chain_start({"name": "i"}, {}, run_id=inner, parent_run_id=outer)
    handler.on_chain_end({}, run_id=inner, parent_run_id=outer)
    handler.on_chain_end({}, run_id=outer)
    assert _markers(kv, "task.start") == [str(outer)]
    assert _markers(kv, "task.end") == [str(outer)]


def test_user_ending_the_task_mid_chain_gets_no_second_task_end() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv)
    run = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=run)
    kv.end_task(str(run))
    kv._runner.reset_mock()
    handler.on_chain_end({}, run_id=run)
    assert _markers(kv, "task.end") == []
    assert _markers(kv, "step.message") == []  # nothing emitted into a closed task
    kv._runner.end_task.assert_not_called()


def test_decorator_and_add_step_inside_a_handler_run_share_its_task() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv)

    @kv.step(kind="step.resource", verb="GET")
    def fetch() -> str:
        return "ok"

    run = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=run)
    fetch()
    kv.add_step("step.resource", step_name="adhoc", verb="GET")
    tasks = {
        c.args[0].task_id
        for c in kv._runner.record.call_args_list
        if c.args[0].step_name in ("fetch", "adhoc")
    }
    assert tasks == {str(run)}
    handler.on_chain_end({}, run_id=run)
