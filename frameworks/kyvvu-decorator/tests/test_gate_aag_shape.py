"""Decorated gates record their kind and decision in the AAG fields."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest

from kyvvu import GateDenied, Kyvvu, KyvvuBlockedError
from kyvvu.schemas import Action, ActionKind, EvalResult
from kyvvu_templates import BehaviorTemplate


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="gate", agent_id="agent")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return kv


def _gate(kv: Kyvvu) -> Any:
    gates = [
        call.args[0] for call in kv.runner.record.call_args_list
        if call.args[0].kind is ActionKind.step_gate
    ]
    assert len(gates) == 1
    return gates[0]


def test_completed_gate_records_human_kind_and_pass_decision() -> None:
    kv = _client()

    @kv.step(ActionKind.step_gate)
    def approve() -> str:
        return "approved"

    kv.start_task()
    assert approve() == "approved"
    gate = _gate(kv)
    assert gate.properties["kind"] == "human"
    assert "guard" not in gate.properties
    assert gate.output["decision"] == "pass"
    assert gate.output["result"] == "approved"
    assert gate.output["status"] == "success"
    assert isinstance(gate.output["execution_time_seconds"], float)


def test_gate_decision_survives_disabled_output_capture() -> None:
    kv = _client()

    @kv.step(ActionKind.step_gate, properties={"kind": "guardrail"}, capture_output=False)
    def check() -> str:
        return "private check result"

    kv.start_task()
    assert check() == "private check result"
    gate = _gate(kv)
    assert gate.properties["kind"] == "guardrail"
    assert "guard" not in gate.properties
    assert gate.output["decision"] == "pass"
    assert "private check result" not in str(gate.output)


@pytest.mark.parametrize(
    "failure", [GateDenied("rejected"), RuntimeError("crashed")],
    ids=["explicit-denial", "gate-crash"],
)
def test_failed_gate_records_deny_and_propagates_the_failure(failure: Exception) -> None:
    kv = _client()

    @kv.step(ActionKind.step_gate, properties={"kind": "human"})
    def approve() -> None:
        raise failure

    kv.start_task()
    with pytest.raises(type(failure)) as caught:
        approve()
    assert caught.value is failure
    gate = _gate(kv)
    assert gate.properties["kind"] == "human"
    assert "guard" not in gate.properties
    assert gate.output["decision"] == "deny"
    assert gate.output["status"] == "failed"


def test_async_gate_records_its_decision_when_output_capture_is_disabled() -> None:
    kv = _client()

    @kv.step(ActionKind.step_gate, properties={"kind": "human"}, capture_output=False)
    async def approve() -> None:
        raise GateDenied("no")

    async def run() -> None:
        kv.start_task()
        with pytest.raises(GateDenied):
            await approve()

    asyncio.run(run())
    gate = _gate(kv)
    assert gate.properties["kind"] == "human"
    assert "guard" not in gate.properties
    assert gate.output["decision"] == "deny"


def test_policy_blocked_gate_records_a_deny_decision(tmp_path: Path) -> None:
    """The engine records the blocked gate (D1), with a deny decision, once."""
    import json

    from kyvvu_engine import KyvvuSettings

    kv = Kyvvu(
        settings=KyvvuSettings(
            policies=[{
                "id": 1, "name": "no gates", "enforcement_point": "step_execution",
                "rule_type": "step_forbidden_for_classification",
                "params": {"forbidden_kind": "step.gate", "agent_risk_classifications": ["high"]},
                "severity": "critical", "enabled": True,
            }],
            agent_key="gate", log_location=str(tmp_path / "trace.jsonl"),
            incident_location=None, sweep_enabled=False,
        ),
        agent_id="agent",
        risk_classification="high",
    )
    try:
        kv.start_task()

        @kv.step(ActionKind.step_gate, properties={"kind": "human"})
        def approve() -> None:
            pytest.fail("a blocked gate must not execute")

        with pytest.raises(KyvvuBlockedError):
            approve()
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()
        assert kv.flush(timeout=5)
    finally:
        kv.runner.stop()
    rows = [json.loads(line) for line in (tmp_path / "trace.jsonl").read_text().splitlines()]
    gates = [r for r in rows if r.get("kind") == "step.gate" and "enforcement_point" not in r]
    assert len(gates) == 1
    gate = gates[0]
    assert gate["properties"]["kind"] == "human"
    assert "guard" not in gate["properties"]
    assert gate["output"]["status"] == "blocked"
    assert gate["output"]["decision"] == "deny"


@pytest.mark.parametrize("decision", ["pass", "deny"])
def test_human_approval_pattern_maps_the_decision_into_output(decision: str) -> None:
    pattern = (
        Path(__file__).resolve().parents[3]
        / "frameworks/kyvvu-decorator/docs/templates" / "human-in-the-loop.pattern.yaml"
    )
    matched = BehaviorTemplate.from_path(pattern).match({
        "event": "approve", "approver": "reviewer", "decision": decision,
    })
    assert matched is not None
    assert matched["kind"] == "step.gate"
    assert matched["properties"]["kind"] == "human"
    assert "guard" not in matched["properties"]
    assert matched["output"]["decision"] == decision
