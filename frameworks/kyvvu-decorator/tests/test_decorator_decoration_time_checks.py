"""``@kv.step`` refuses at decoration time what it cannot record honestly.

* A generator (or async generator) function returns its generator before any
  of its body runs, so the step would be recorded as a success with
  ``'<generator object ...>'`` as its result. Generator steps are not
  supported in 1.0: decoration raises ``TypeError``.
* The caller's own ``properties`` and ``meta`` are refused, by path, exactly
  as ``add_step`` refuses them. Only captured values (arguments, return
  values, template-extracted properties) are coerced.
"""
from __future__ import annotations

from typing import Any, AsyncIterator, Iterator
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuValidationError
from kyvvu.schemas import Action, Behavior, EvalResult


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id="agent-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    runner.is_task_closed.return_value = False
    kv._runner = runner
    return kv


def _recorded(kv: Kyvvu) -> list[Behavior]:
    return [call.args[0] for call in kv.runner.record.call_args_list]  # type: ignore[attr-defined]


def test_generator_function_is_refused_at_decoration() -> None:
    kv = _client()
    with pytest.raises(TypeError, match="generator steps are not supported in Kyvvu 1.0"):
        @kv.step(kind="step.model")
        def rows() -> Iterator[int]:
            yield 1


def test_async_generator_function_is_refused_at_decoration() -> None:
    kv = _client()
    with pytest.raises(TypeError, match="consumes the generator"):
        @kv.step(kind="step.model")
        async def tokens() -> AsyncIterator[str]:
            yield "a"


def test_the_consumer_of_a_generator_can_be_decorated() -> None:
    kv = _client()

    def rows() -> Iterator[int]:
        yield from (1, 2)

    @kv.step(kind="step.model")
    def all_rows() -> list[int]:
        return list(rows())

    kv.start_task()
    assert all_rows() == [1, 2]
    step = _recorded(kv)[-1]
    assert step.output is not None and step.output["result"] == [1, 2]


@pytest.mark.parametrize(
    ("kwargs", "path"),
    [
        ({"properties": {"rate": float("nan")}}, "properties.rate"),
        ({"properties": {"ids": (1, 2)}}, "properties.ids"),
        ({"properties": {"big": 2**60}}, "properties.big"),
        ({"meta": {"when": object()}}, "meta.when"),
    ],
)
def test_caller_payloads_are_refused_not_coerced(kwargs: dict[str, Any], path: str) -> None:
    kv = _client()
    with pytest.raises(KyvvuValidationError, match=path.replace(".", r"\.")):
        kv.step(kind="step.model", **kwargs)


def test_add_step_refuses_the_same_values() -> None:
    kv = _client()
    kv.start_task()
    with pytest.raises(KyvvuValidationError, match=r"properties\.rate"):
        kv.add_step(kind="step.model", properties={"rate": float("nan")})


def test_reserved_meta_key_is_refused_at_decoration() -> None:
    kv = _client()
    with pytest.raises(KyvvuValidationError, match="reserved"):
        kv.step(kind="step.model", meta={"kyvvu.eval": {}})


def test_valid_caller_payloads_pass_through_unchanged() -> None:
    kv = _client()

    @kv.step(kind="step.model", properties={"model": "m", "n": 1}, meta={"parent_agent_id": "a"})
    def call() -> str:
        return "ok"

    kv.start_task()
    call()
    step = _recorded(kv)[-1]
    assert step.properties is not None
    assert {k: step.properties[k] for k in ("model", "n")} == {"model": "m", "n": 1}
    assert step.meta == {"parent_agent_id": "a"}


def test_captured_arguments_are_still_coerced() -> None:
    kv = _client()

    @kv.step(kind="step.model")
    def call(values: tuple[int, ...]) -> float:
        return float("nan")

    kv.start_task()
    call((1, 2))
    step = _recorded(kv)[-1]
    assert step.input == {"values": [1, 2]}
    assert step.output is not None and isinstance(step.output["result"], str)
