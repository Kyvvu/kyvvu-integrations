"""Evidence required from a real host replay of an engine policy case."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.suite import contains_fields


@dataclass(frozen=True)
class Observation:
    intended: dict[str, Any]
    decision: str
    body_executed: bool
    native_exception: str | None = None
    needs_only_approval: bool = False


@dataclass(frozen=True)
class ConformanceEvidence:
    observations: list[Observation]
    exported: list[dict[str, Any]]
    platform_callers: list[str]
    not_applicable: str | None = None
    stops_on_block: bool = False
    block_reference: str | None = None

    def __post_init__(self) -> None:
        if self.not_applicable is not None:
            if not self.not_applicable.strip():
                raise ValueError("a not-applicable case requires a reason")
            if self.observations or self.exported or self.platform_callers:
                raise ValueError("not-applicable evidence cannot also claim execution")


def action_identity(action: dict[str, Any]) -> tuple[Any, Any, Any]:
    kind = action.get("kind", "registration")
    return kind, action.get("task_id"), None if kind.startswith("task.") else action.get("action_id")


def observed_prefix(
    expected: list[dict[str, Any]], evidence: ConformanceEvidence,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Align fixture actions with host events, ending only at an expected veto."""
    assert evidence.block_reference and evidence.block_reference.strip(), "step 4: stops_on_block requires a citation"
    remaining = list(enumerate(expected, 1))
    aligned = []
    stopped: Observation | None = None
    identities = [action_identity(step.get("action", step.get("registration", {}))) for step in expected]
    for actual in evidence.observations:
        if stopped:
            assert (actual.intended.get("kind") == "task.error" and actual.decision == "allow"
                    and not actual.body_executed
                    and actual.intended.get("task_id") == stopped.intended.get("task_id")), (
                "step 4: host continued after its terminal block"
            )
            aligned.append({"action": actual.intended, "expect": "allow"})
            continue
        identity = action_identity(actual.intended)
        if remaining and identity == identities[remaining[0][0] - 1]:
            _, step = remaining.pop(0)
        else:
            assert identity not in identities, "step 4: not every case step reached the engine before block"
            # Incidental host actions still require enforcement and export evidence.
            step = {"action": actual.intended, "expect": "allow" if actual.decision == "block" else actual.decision}
        aligned.append(step)
        if actual.decision == "block":
            assert actual.native_exception and actual.native_exception.strip(), (
                "step 4: terminal block did not raise the host's native exception"
            )
            stopped = actual
    assert stopped or not remaining, "step 4: not every case step reached the engine; block was not observed"
    unreachable = []
    for number, step in remaining:
        action = step.get("action", step.get("registration", {}))
        unreachable.append(f"action {number} ({action.get('kind', 'registration')} "
                           f"{action.get('action_id', action.get('step_name', ''))})")
    return aligned, unreachable


def check_case(path: Path, evidence: ConformanceEvidence) -> list[str]:
    if evidence.not_applicable is not None:
        return []
    case = read_yaml(path)
    expected = [step for step in case["action_sequence"] if "action" in step or "registration" in step]
    unreachable: list[str] = []
    if evidence.stops_on_block:
        expected, unreachable = observed_prefix(expected, evidence)
    assert len(evidence.observations) == len(expected), "step 4: not every case step reached the engine"
    for number, (step, actual) in enumerate(zip(expected, evidence.observations, strict=True), 1):
        assert actual.decision == step["expect"], (
            f"step 4: action {number}: expected {step['expect']}, got {actual.decision}"
        )
        intended = step["action"] if "action" in step else step["registration"]
        assert contains_fields(actual.intended, intended), (
            f"step 4: action {number}: engine received a different AAG action"
        )
        if "registration" in step:
            continue
        if step["expect"] == "block" or not intended["kind"].startswith("task."):
            assert actual.body_executed == (step["expect"] != "block"), (
                f"step 4: action {number}: decision did not take effect before the body"
            )
        identity = {key: value for key, value in intended.items()
                    if key in {"agent_id", "task_id", "action_id", "kind", "verb", "step_name"}}
        # Task boundaries have no action identity on the engine's wire format.
        if intended["kind"].startswith("task."):
            identity.pop("action_id", None)
        assert any(contains_fields(wire, identity) for wire in evidence.exported), (
            f"step 8: action {number}: missing from the engine exporter"
        )
    assert all(caller.startswith("kyvvu_engine.") for caller in evidence.platform_callers), (
        "step 8: integration reached the platform outside the engine"
    )
    return unreachable
