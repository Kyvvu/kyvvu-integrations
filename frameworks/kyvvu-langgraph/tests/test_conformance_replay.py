"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path

import pytest

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import langgraph


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/current_is/decisions.yaml"
    evidence = langgraph(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_pending_gates_are_required_and_replayed():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/step_requires_gate/scenario-01-gate-states.yaml'
    evidence = langgraph(path)
    assert evidence.not_applicable is None
    check_case(path, evidence)


@pytest.mark.parametrize('case', ['current_is/decisions.yaml',
                                  'execution_max_steps/parallel-pair.yaml',
                                  'execution_max_steps/demo-research.yaml',
                                  'step_requires_gate/scenario-01-gate-states.yaml'])
def test_every_sequence_crosses_a_compiled_graph(monkeypatch, case):
    from langgraph.graph.state import CompiledStateGraph

    def unavailable(*args, **kwargs):
        raise RuntimeError('compiled host unavailable')

    monkeypatch.setattr(CompiledStateGraph, 'invoke', unavailable)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies' / case
    with pytest.raises(RuntimeError, match='compiled host unavailable'):
        langgraph(path)


def test_pending_and_lifecycle_cases_observe_host_execution():
    root = Path(__file__).resolve().parents[3]
    for case in ['execution_max_steps/parallel-pair.yaml', 'execution_max_steps/demo-research.yaml']:
        path = engine_source(root) / "conformance/policies" / case
        evidence = langgraph(path)
        check_case(path, evidence)
        assert evidence.not_applicable is None
        assert all(item.body_executed == (item.decision != "block") for item in evidence.observations)
        if "parallel-pair" in case:
            assert "output" not in evidence.observations[0].intended


def test_bound_gate_cases_preserve_named_calls():
    root = Path(__file__).resolve().parents[3]
    for name in ('bound-action.yaml', 'bound-parallel.yaml', 'bound-window.yaml'):
        path = engine_source(root) / 'conformance/policies/step_requires_gate' / name
        evidence = langgraph(path)
        assert evidence.not_applicable is None
        check_case(path, evidence)
