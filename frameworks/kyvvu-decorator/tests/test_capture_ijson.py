"""Captured values are coerced to I-JSON; recording never fails the host's call.

The engine's ``Behavior`` refuses non-I-JSON payloads. Values the decorator integration captures
(decorated arguments and return values, ``add_step`` input/output, framework
callback payloads) are coerced deterministically instead. Explicit
``add_step`` properties/meta stay strict, because policies read them.
"""

from __future__ import annotations

import datetime as dt
import math
import uuid
from decimal import Decimal
from enum import Enum
from typing import Any
from unittest.mock import MagicMock

import pytest
from kyvvu_engine._ijson import to_ijson
from pydantic import BaseModel

from kyvvu import Kyvvu, KyvvuValidationError
from kyvvu.schemas import Action, ActionKind, EvalResult


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id="agent-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return kv


def _last_recorded(kv: Kyvvu) -> Any:
    return kv.runner.record.call_args_list[-1].args[0]  # type: ignore[attr-defined]


class _Colour(Enum):
    RED = "red"


class _Message(BaseModel):
    content: str


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ((1, 2), [1, 2]),
        ({3, 1, 2}, [1, 2, 3]),
        (frozenset({"b", "a"}), ["a", "b"]),
        (dt.datetime(2026, 10, 14, 12, 0, tzinfo=dt.timezone.utc), "2026-10-14T12:00:00+00:00"),
        (dt.date(2026, 10, 14), "2026-10-14"),
        (Decimal("1.10"), "1.10"),
        (uuid.UUID(int=1), "00000000-0000-0000-0000-000000000001"),
        (float("nan"), "NaN"),
        (float("inf"), "Infinity"),
        (float("-inf"), "-Infinity"),
        (2**53 - 1, 2**53 - 1),
        (2**53, str(2**53)),
        (-(2**60), str(-(2**60))),
        (b"\x00\x01\x02", "<bytes len=3>"),
        ({1: "a", None: "b"}, {"1": "a", "None": "b"}),
        (_Colour.RED, "red"),
        (_Message(content="hi"), {"content": "hi"}),
        ("bad\ud800char", "bad�char"),
    ],
)
def test_coercion_table(value: Any, expected: Any) -> None:
    coerced = Kyvvu.capture_value(value)
    assert coerced == expected
    assert to_ijson(coerced) == coerced


def test_unknown_objects_fall_back_to_repr() -> None:
    class Thing:
        def __repr__(self) -> str:
            return "<Thing>"

    assert Kyvvu.capture_value({"x": [Thing()]}) == {"x": ["<Thing>"]}


def test_a_cycle_does_not_recurse_forever() -> None:
    loop: list[Any] = []
    loop.append(loop)
    to_ijson(Kyvvu.capture_value(loop))


def test_decorated_function_with_datetime_nan_and_tuple_runs_and_records_coerced_values() -> None:
    kv = _client()
    kv.start_task()
    when = dt.datetime(2026, 10, 14, 9, 30, tzinfo=dt.timezone.utc)

    @kv.step(ActionKind.step_model)
    def score(at: dt.datetime, value: float, pair: tuple[int, int]) -> tuple[float, dt.datetime]:
        return (value, at)

    result = score(when, float("nan"), (1, 2))

    assert math.isnan(result[0]) and result[1] == when
    recorded = _last_recorded(kv)
    assert recorded.input == {"at": "2026-10-14T09:30:00+00:00", "value": "NaN", "pair": [1, 2]}
    assert recorded.output["result"] == ["NaN", "2026-10-14T09:30:00+00:00"]
    to_ijson(recorded.input)
    to_ijson(recorded.output)


def test_add_step_coerces_input_and_output() -> None:
    kv = _client()
    kv.start_task()
    kv.add_step(
        ActionKind.step_model, "m",
        input={"at": dt.date(2026, 1, 2), "ids": {2, 1}},
        output={"score": float("inf"), "big": 2**64},
    )
    recorded = _last_recorded(kv)
    assert recorded.input == {"at": "2026-01-02", "ids": [1, 2]}
    assert recorded.output == {"score": "Infinity", "big": str(2**64)}


@pytest.mark.parametrize("field", ["properties", "meta"])
def test_add_step_explicit_properties_and_meta_stay_strict(field: str) -> None:
    kv = _client()
    kv.start_task()
    with pytest.raises(KyvvuValidationError, match=r"tags.*tuple"):
        kv.add_step(ActionKind.step_model, "m", **{field: {"tags": ("a", "b")}})


def test_framework_payloads_are_coerced() -> None:
    from kyvvu.integrations._base import FrameworkAdapter

    kv = _client()
    adapter: Any = FrameworkAdapter(kv)
    tid = kv.start_task()
    adapter.emit_step(
        {"event": "on_llm_start", "kind": "step.model", "name": "m", "task_id": tid},
        input_data={"messages": [_Message(content="hi")], "when": dt.date(2026, 1, 1)},
        step_run_id="run-1",
    )
    adapter.record_step("run-1", output={"status": "success", "result": (float("nan"),)})
    recorded = _last_recorded(kv)
    assert recorded.input == {"messages": [{"content": "hi"}], "when": "2026-01-01"}
    assert recorded.output["result"] == ["NaN"]
    to_ijson(recorded.output)
