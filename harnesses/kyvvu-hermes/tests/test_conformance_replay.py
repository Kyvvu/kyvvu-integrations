"""A pinned engine case reaches a real Hermes Agent, the engine and its exporter."""
from pathlib import Path

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source

from tests.hermes_conformance import conformance


def test_real_hermes_enforces_a_pinned_case() -> None:
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/domain_allowlist/decisions.yaml"
    evidence = conformance(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_pending_call_counts_while_its_body_is_open() -> None:
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/execution_max_steps/parallel-pair.yaml"
    evidence = conformance(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
