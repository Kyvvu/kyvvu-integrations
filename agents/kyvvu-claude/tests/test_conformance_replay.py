"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import claude


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/domain_allowlist/decisions.yaml"
    evidence = claude(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_conformance_uses_a_separate_sidecar_and_installed_hook(monkeypatch):
    import subprocess
    from fastapi.testclient import TestClient

    def forbidden(*args, **kwargs):
        raise AssertionError('in-process transport is not host evidence')

    monkeypatch.setattr(TestClient, '__init__', forbidden)
    calls = []
    original = subprocess.run

    def run(command, *args, **kwargs):
        calls.append(command)
        return original(command, *args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', run)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/domain_allowlist/decisions.yaml'
    check_case(path, claude(path))
    assert any('kyvvu-claude-hook' in str(command[0]) for command in calls)
