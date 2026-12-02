"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path
import pytest

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import decorator


@pytest.mark.parametrize("case", [
    "execution_max_steps/demo-crewai-research.yaml",
    "execution_max_steps/demo-finance.yaml",
])
def test_recorded_message_completion_uses_the_decorators_template(case):
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies" / case
    evidence = decorator(path)
    assert evidence.not_applicable is None
    check_case(path, evidence)


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/current_is/decisions.yaml"
    evidence = decorator(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_registration_refusal_uses_the_public_registration_call():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/field_not_empty/support-registration-refusal.yaml'
    evidence = decorator(path)
    check_case(path, evidence)
    assert [step.decision for step in evidence.observations] == ['block', 'allow']
    assert evidence.platform_callers


def test_large_and_empty_inputs_remain_required_after_capture_regression(monkeypatch):
    import pytest

    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/field_not_empty/decisions.yaml'
    monkeypatch.setattr('kyvvu._decorator._capture_input', lambda *args: {})
    evidence = decorator(path)
    assert evidence.not_applicable is None
    with pytest.raises(AssertionError):
        check_case(path, evidence)


@pytest.mark.parametrize('name', ['bound-parallel.yaml', 'bound-window.yaml'])
def test_bound_gate_cases_include_refused_call_id_reuse(name):
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/step_requires_gate' / name
    evidence = decorator(path)
    assert evidence.not_applicable is None
    check_case(path, evidence)
