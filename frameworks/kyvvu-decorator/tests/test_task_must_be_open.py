"""A write into a task this client does not have open is refused.

A task is written by the client that started it, between ``start_task`` and
``end_task`` / ``error_task``. Accepting a write outside that window started a
second, independently numbered record of the task (the runner opens a fresh
buffer from seq 1). In 1.0 continuing a task after it ended or from another
process is refused, so a later version can define it without breaking anyone.

This is a refusal, not a guess: nothing here selects some other open task.
"""

from __future__ import annotations

import asyncio
from contextvars import copy_context
from typing import Any
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu.schemas import Action, ActionKind, EvalResult, Verb

_NOT_OPEN = "not open in this client"


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id="agent-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return kv


def _recorded_kinds(kv: Kyvvu) -> list[ActionKind]:
    return [call.args[0].kind for call in kv.runner.record.call_args_list]  # type: ignore[attr-defined]


@pytest.mark.parametrize("method", ["end_task", "idle_task", "error_task"])
def test_lifecycle_on_a_task_never_started_here_is_refused(method: str) -> None:
    kv = _client()
    with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
        getattr(kv, method)("started-by-another-process")
    kv.runner.record.assert_not_called()  # type: ignore[attr-defined]
    kv.runner.end_task.assert_not_called()  # type: ignore[attr-defined]


@pytest.mark.parametrize("method", ["end_task", "idle_task", "error_task"])
def test_lifecycle_on_an_ended_task_is_refused(method: str) -> None:
    kv = _client()
    tid = kv.start_task()
    kv.end_task(tid)
    before = len(_recorded_kinds(kv))
    with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
        getattr(kv, method)(tid)
    assert len(_recorded_kinds(kv)) == before
    assert kv.runner.end_task.call_count == 1  # type: ignore[attr-defined]


def test_add_step_into_a_task_never_started_here_is_refused() -> None:
    kv = _client()
    with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
        kv.add_step(ActionKind.step_resource, "send", verb=Verb.POST, task_id="elsewhere")
    kv.runner.evaluate.assert_not_called()  # type: ignore[attr-defined]
    kv.runner.record.assert_not_called()  # type: ignore[attr-defined]


def test_add_step_into_an_ended_task_is_refused() -> None:
    kv = _client()
    tid = kv.start_task()
    kv.end_task()
    with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
        kv.add_step(ActionKind.step_resource, "send", verb=Verb.POST, task_id=tid)
    assert _recorded_kinds(kv) == [ActionKind.task_start, ActionKind.task_end]


def test_a_context_still_naming_an_ended_task_cannot_record_into_it() -> None:
    """A copied context keeps the task id after another context ends the task."""
    kv = _client()
    tid = kv.start_task()

    @kv.step(ActionKind.step_model)
    def generate() -> None:
        raise AssertionError("must not run")

    stale = copy_context()  # still selects tid
    kv.end_task()

    def later() -> None:
        assert kv.current_task_id == tid
        with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
            generate()
        with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
            kv.add_step(ActionKind.step_resource, "send", verb=Verb.POST)
        with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
            kv.end_task()

    stale.run(later)
    assert _recorded_kinds(kv) == [ActionKind.task_start, ActionKind.task_end]


def test_async_decorated_step_into_an_ended_task_is_refused() -> None:
    kv = _client()
    tid = kv.start_task()

    @kv.step(ActionKind.step_model)
    async def generate() -> None:
        raise AssertionError("must not run")

    stale = copy_context()
    kv.end_task()

    def later() -> None:
        with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
            asyncio.run(generate())

    stale.run(later)
    assert tid not in kv.active_task_ids


def test_start_task_with_an_open_task_id_is_refused() -> None:
    kv = _client()
    kv.start_task("t1")
    with pytest.raises(KyvvuConfigError, match="already open"):
        kv.start_task("t1")
    assert _recorded_kinds(kv) == [ActionKind.task_start]
    assert kv.active_task_ids == frozenset({"t1"})
    assert kv.current_task_id == "t1"


def test_adhoc_task_start_into_an_open_task_is_refused() -> None:
    kv = _client()
    kv.start_task("t1")
    with pytest.raises(KyvvuConfigError, match="already open"):
        kv.add_step(ActionKind.task_start, task_id="t1")
    assert _recorded_kinds(kv) == [ActionKind.task_start]


def test_adhoc_boundaries_have_their_lifecycle_effect() -> None:
    """add_step(task.start) opens the task; add_step(task.end) closes and flushes it."""
    kv = _client()
    kv.add_step(ActionKind.task_start, task_id="adhoc")
    assert "adhoc" in kv.active_task_ids
    kv.add_step(ActionKind.step_model, "think", task_id="adhoc")
    kv.add_step(ActionKind.task_end, task_id="adhoc")
    assert "adhoc" not in kv.active_task_ids
    kv.runner.end_task.assert_called_once_with("adhoc")  # type: ignore[attr-defined]
    with pytest.raises(KyvvuConfigError, match=_NOT_OPEN):
        kv.add_step(ActionKind.step_model, "late", task_id="adhoc")


def test_adhoc_task_error_closes_the_task() -> None:
    kv = _client()
    kv.start_task("t1")
    kv.add_step(ActionKind.task_error, task_id="t1")
    assert "t1" not in kv.active_task_ids
    kv.runner.end_task.assert_called_once_with("t1")  # type: ignore[attr-defined]


def test_resume_task_semantics_are_unchanged() -> None:
    kv = _client()
    kv.start_task("t1")

    def other_request() -> None:
        kv.resume_task("t1")
        kv.add_step(ActionKind.step_model, "think")
        kv.end_task()

    copy_context().run(other_request)
    with pytest.raises(KyvvuConfigError, match="not active"):
        kv.resume_task("t1")


def test_framework_completion_after_the_task_closed_is_dropped() -> None:
    from kyvvu.integrations._base import FrameworkAdapter

    kv = _client()
    adapter: Any = FrameworkAdapter(kv)
    tid = kv.start_task()
    adapter.emit_step(
        {"event": "on_llm_start", "kind": "step.model", "name": "m", "task_id": tid},
        input_data=None, step_run_id="run-1",
    )
    kv.end_task(tid)
    before = len(_recorded_kinds(kv))
    adapter.record_step("run-1", output={"status": "success"})
    assert len(_recorded_kinds(kv)) == before
    assert "run-1" not in adapter.pending_steps
