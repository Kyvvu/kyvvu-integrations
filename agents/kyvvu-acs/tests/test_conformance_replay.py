"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import acs


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/domain_allowlist/decisions.yaml"
    evidence = acs(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_conformance_uses_a_separate_guardian(monkeypatch):
    from kyvvu_acs.guardian import KyvvuGuardian

    def forbidden(*args, **kwargs):
        raise AssertionError('an in-process Guardian is not subprocess evidence')

    monkeypatch.setattr(KyvvuGuardian, 'decide', forbidden)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/domain_allowlist/decisions.yaml'
    check_case(path, acs(path))
