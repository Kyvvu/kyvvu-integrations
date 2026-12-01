"""The decorator re-checks the task at every recording boundary.

``require_open_task`` runs before the decorated function, but the function may
itself close the task (``kv.end_task()`` inside it), and another context can
close it while an async step awaits. A completion recorded after that would
start a second record of the task (the runner opens a fresh buffer from seq 1),
so it is dropped with a warning -- never raised into the host's return.

Exception text is captured, not caller-supplied: it is coerced to I-JSON so an
exception message with a lone surrogate cannot lose the failed step.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult

_LONE_SURROGATE = "bad \ud800 text"


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id="agent-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    runner.is_task_closed.return_value = False
    kv._runner = runner
    return kv


def _recorded(kv: Kyvvu) -> list[Behavior]:
    return [call.args[0] for call in kv.runner.record.call_args_list]  # type: ignore[attr-defined]


def test_sync_step_that_ends_its_own_task_drops_its_completion(caplog: pytest.LogCaptureFixture) -> None:
    kv = _client()
    kv.start_task()

    @kv.step(kind="step.model")
    def finish() -> str:
        kv.end_task()
        return "done"

    with caplog.at_level(logging.WARNING):
        assert finish() == "done"
    kinds = [b.kind for b in _recorded(kv)]
    assert kinds[-1] is ActionKind.task_end
    assert ActionKind.step_model not in kinds
    assert "no longer open" in caplog.text


def test_sync_failure_after_the_task_closed_is_dropped_and_reraised() -> None:
    kv = _client()
    kv.start_task()

    @kv.step(kind="step.model")
    def finish() -> None:
        kv.end_task()
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        finish()
    assert ActionKind.step_model not in [b.kind for b in _recorded(kv)]


def test_async_completion_after_another_context_closed_the_task_is_dropped() -> None:
    kv = _client()
    tid = kv.start_task()

    async def scenario() -> Any:
        gate = asyncio.Event()

        @kv.step(kind="step.model")
        async def slow() -> str:
            await gate.wait()
            return "late"

        async def closer() -> None:
            await asyncio.sleep(0)
            kv.end_task(tid)
            gate.set()

        return await asyncio.gather(slow(), closer())

    result, _ = asyncio.run(scenario())
    assert result == "late"
    kinds = [b.kind for b in _recorded(kv)]
    assert kinds[-1] is ActionKind.task_end
    assert ActionKind.step_model not in kinds


def test_blocked_step_into_a_task_closed_during_evaluation_is_not_recorded() -> None:
    kv = _client()
    tid = kv.start_task()
    blocked = EvalResult(action=Action.block, risk_score=1.0)

    def evaluate(behavior: Behavior, *_: Any) -> EvalResult:
        if behavior.kind is not ActionKind.step_model:
            return EvalResult(action=Action.allow, risk_score=0.0)
        kv.end_task(tid)
        raise KyvvuBlockedError(blocked)

    kv.runner.evaluate.side_effect = evaluate  # type: ignore[attr-defined]

    @kv.step(kind="step.model")
    def call() -> None:
        raise AssertionError("must not run")

    with pytest.raises(KyvvuBlockedError):
        call()
    assert ActionKind.step_model not in [b.kind for b in _recorded(kv)]


@pytest.mark.parametrize("use_async", [False, True])
def test_exception_text_is_coerced_to_ijson(use_async: bool) -> None:
    kv = _client()
    kv.start_task()

    if use_async:
        @kv.step(kind="step.model")
        async def afail() -> None:
            raise ValueError(_LONE_SURROGATE)

        with pytest.raises(ValueError):
            asyncio.run(afail())
    else:
        @kv.step(kind="step.model")
        def fail() -> None:
            raise ValueError(_LONE_SURROGATE)

        with pytest.raises(ValueError):
            fail()

    step = next(b for b in _recorded(kv) if b.kind is ActionKind.step_model)
    assert step.output is not None
    assert step.output["error"] == "bad � text"
    # A real runner re-validates: the coerced step must pass.
    Behavior.model_validate(step.model_dump())


def test_unprintable_exception_still_records_the_failed_step() -> None:
    kv = _client()
    kv.start_task()

    class Unprintable(Exception):
        def __str__(self) -> str:
            raise RuntimeError("no")

    @kv.step(kind="step.model")
    def fail() -> None:
        raise Unprintable()

    with pytest.raises(Unprintable):
        fail()
    step = next(b for b in _recorded(kv) if b.kind is ActionKind.step_model)
    assert step.output is not None
    assert step.output["error"] == "<unprintable Unprintable>"


def test_adapter_evaluation_failure_text_is_coerced() -> None:
    from kyvvu.integrations._base import FrameworkAdapter

    kv = _client()
    adapter: Any = FrameworkAdapter(kv)
    tid = kv.start_task()
    kv.runner.evaluate.side_effect = RuntimeError(_LONE_SURROGATE)  # type: ignore[attr-defined]
    with pytest.raises(RuntimeError):
        adapter.emit_step(
            {"event": "on_llm_start", "kind": "step.model", "name": "m", "task_id": tid},
            input_data=None, step_run_id="run-1",
        )
    step = _recorded(kv)[-1]
    assert step.output is not None
    assert step.output["error"] == "bad � text"
    Behavior.model_validate(step.model_dump())
