"""A decorated ``step.gate`` passes unless it raises ``GateDenied`` (#569).

The decorator records ``output.decision`` itself after the function
finishes: ``"pass"`` on a normal return, ``"deny"`` on ``GateDenied`` (re-raised)
or on any other exception (propagated unchanged). The template carries no
decision.
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest

import kyvvu
from kyvvu import GateDenied, Kyvvu, KyvvuBlockedError, KyvvuError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, EvalResult


@pytest.fixture(autouse=True)
def _clear_context() -> Any:
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://t", api_key="KvKey-t", agent_key="a", agent_id="ag-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return kv


def _gates(kv: Kyvvu) -> list[Any]:
    return [
        c.args[0]
        for c in kv.runner.record.call_args_list
        if c.args[0].kind is ActionKind.step_gate
    ]


def _decision(behavior: Any) -> str:
    assert behavior.properties["kind"] in {"human", "guardrail"}
    assert "guard" not in behavior.properties
    return str(behavior.output["decision"])


class TestExceptionShape:
    def test_exported_from_the_package(self) -> None:
        assert kyvvu.GateDenied is GateDenied
        assert "GateDenied" in kyvvu.__all__

    def test_is_not_a_block_and_not_a_kyvvu_error(self) -> None:
        assert not issubclass(GateDenied, KyvvuBlockedError)
        assert not issubclass(GateDenied, KyvvuError)
        assert issubclass(GateDenied, Exception)


class TestSync:
    def test_normal_return_records_pass(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        def approve(action: str) -> str:
            return "whatever, even a denial-looking string: DENIED"

        kv.start_task()
        assert approve("x").startswith("whatever")
        (gate,) = _gates(kv)
        assert _decision(gate) == "pass"
        assert gate.properties["kind"] == "human"
        assert gate.output["status"] == "success"

    def test_gate_denied_records_deny_and_reraises_the_same_exception(self) -> None:
        kv = _kv()
        denial = GateDenied("no")

        @kv.step(ActionKind.step_gate)
        def approve(action: str) -> None:
            raise denial

        kv.start_task()
        with pytest.raises(GateDenied) as info:
            approve("x")
        assert info.value is denial
        (gate,) = _gates(kv)
        assert _decision(gate) == "deny"
        assert gate.output["error_type"] == "GateDenied"

    def test_any_other_exception_records_deny_and_propagates_unchanged(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        def approve(action: str) -> None:
            raise RuntimeError("approver crashed")

        kv.start_task()
        with pytest.raises(RuntimeError, match="approver crashed"):
            approve("x")
        (gate,) = _gates(kv)
        assert _decision(gate) == "deny"

    def test_kind_is_configurable_and_code_wins_the_decision(self) -> None:
        kv = _kv()

        @kv.step(
            ActionKind.step_gate,
            properties={"kind": "human"},
        )
        def approve(action: str) -> None:
            raise GateDenied("no")

        kv.start_task()
        with pytest.raises(GateDenied):
            approve("x")
        (gate,) = _gates(kv)
        assert _decision(gate) == "deny"

    def test_a_result_keyword_or_parameter_does_not_set_the_decision(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        def approve(action: str, result: str = "fail", **kw: Any) -> None:
            return None

        kv.start_task()
        approve("x", result="fail")
        (gate,) = _gates(kv)
        assert _decision(gate) == "pass"

    def test_other_step_types_get_no_gate_kind(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_model)
        def call(prompt: str) -> str:
            return "ok"

        kv.start_task()
        call("hi")
        model = [
            c.args[0]
            for c in kv.runner.record.call_args_list
            if c.args[0].kind is ActionKind.step_model
        ][0]
        assert "kind" not in model.properties

    def test_denied_then_approved_in_one_task_records_both(self) -> None:
        kv = _kv()
        answers = iter([False, True])

        @kv.step(ActionKind.step_gate)
        def approve(action: str) -> None:
            if not next(answers):
                raise GateDenied("not yet")

        tid = kv.start_task()
        with pytest.raises(GateDenied):
            approve("x")
        assert kv.current_task_id == tid  # a denial does not end the task
        approve("x")
        assert [_decision(g) for g in _gates(kv)] == ["deny", "pass"]


class TestAsync:
    def test_normal_return_records_pass(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        async def approve(action: str) -> str:
            return "DENIED"

        async def run() -> None:
            kv.start_task()
            await approve("x")

        asyncio.run(run())
        (gate,) = _gates(kv)
        assert _decision(gate) == "pass"

    def test_gate_denied_records_deny_and_reraises(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        async def approve(action: str) -> None:
            raise GateDenied("no")

        async def run() -> None:
            kv.start_task()
            with pytest.raises(GateDenied):
                await approve("x")

        asyncio.run(run())
        (gate,) = _gates(kv)
        assert _decision(gate) == "deny"

    def test_other_exception_records_deny_and_propagates(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate)
        async def approve(action: str) -> None:
            raise ValueError("boom")

        async def run() -> None:
            kv.start_task()
            with pytest.raises(ValueError, match="boom"):
                await approve("x")

        asyncio.run(run())
        (gate,) = _gates(kv)
        assert _decision(gate) == "deny"

    def test_guardrail_kind_configurable(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_gate, properties={"kind": "guardrail"})
        async def approve(action: str) -> None:
            return None

        async def run() -> None:
            kv.start_task()
            await approve("x")

        asyncio.run(run())
        (gate,) = _gates(kv)
        assert gate.properties["kind"] == "guardrail"
        assert _decision(gate) == "pass"
