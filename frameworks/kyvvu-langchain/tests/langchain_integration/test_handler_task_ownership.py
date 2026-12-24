"""The handler owns the task it opens.

It refuses to start inside a task someone else opened, closes only its own, and
notices when user code ended it mid-chain.
"""
from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from langchain_core.runnables import RunnableLambda

from kyvvu import Kyvvu, core
from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuBlockedError, KyvvuConfigError
from kyvvu_integration_tests.recovery import setup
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


@pytest.mark.parametrize("remembered", [100, 0])
def test_a_run_whose_task_was_evicted_withholds_its_answer(monkeypatch: pytest.MonkeyPatch, remembered: int) -> None:
    monkeypatch.setattr(core, "_CLOSED_TASK_LIMIT", remembered)
    kv, handler, sink = setup(graph=False)
    chain = RunnableLambda(lambda value: kv.runner.sweep_stale_tasks(-1))
    with pytest.raises(KyvvuConfigError, match="its answer is withheld"):
        chain.invoke("go", {"callbacks": [handler]})
    assert [step["kind"] for step in sink.steps] == ["task.start", "step.message", "task.idle"]
    assert not handler.owned_tasks and not handler.root_run_ids


def test_a_swallowed_block_is_not_lost_when_the_task_is_evicted_as_it_closes(monkeypatch: pytest.MonkeyPatch) -> None:
    kv, handler, sink = setup(graph=False)
    close = handler.safe_end_task

    def evicted_first(task_id: str, emit: Any) -> None:
        kv.runner.sweep_stale_tasks(-1)
        close(task_id, emit)

    def body(value: str) -> str:
        with pytest.raises(KyvvuBlockedError):
            kv.add_step("step.resource", verb="GET")
        return "answer"

    monkeypatch.setattr(handler, "safe_end_task", evicted_first)
    with pytest.raises(KyvvuConfigError, match="its answer is withheld"):
        RunnableLambda(body).invoke("go", {"callbacks": [handler]})
    assert "task.end" not in [step["kind"] for step in sink.steps]


def test_a_close_that_fails_while_the_task_is_open_keeps_the_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    kv, handler, _ = setup(graph=False)
    monkeypatch.setattr(handler, "emit_task_end", MagicMock(side_effect=OSError))
    assert RunnableLambda(str).invoke("answer", {"callbacks": [handler]}) == "answer"
    assert len(kv.active_task_ids) == 1


def test_an_end_by_another_thread_is_not_an_eviction(monkeypatch: pytest.MonkeyPatch) -> None:
    kv, handler, _ = setup(graph=False)
    ended = kv.task_ended

    def ended_after_the_look(task_id: str) -> bool:
        known = ended(task_id)
        if task_id in kv.active_task_ids:
            kv.end_task(task_id)
        return known

    monkeypatch.setattr(kv, "task_ended", ended_after_the_look)
    monkeypatch.setattr(handler, "safe_end_task", lambda task_id, emit: None)
    assert RunnableLambda(str).invoke("answer", {"callbacks": [handler]}) == "answer"
