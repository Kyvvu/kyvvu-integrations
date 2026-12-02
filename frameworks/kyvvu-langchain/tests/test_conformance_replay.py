"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import callbacks


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/current_is/decisions.yaml"
    evidence = callbacks(path)
    check_case(path, evidence)
    assert [step.body_executed for step in evidence.observations] == [True, False]
    assert len(evidence.exported) >= 2


def test_pending_operation_crosses_the_host_tool_body(monkeypatch):
    import pytest
    from langchain_core.tools import Tool

    def unavailable(*args, **kwargs):
        raise RuntimeError('host tool body unavailable')

    monkeypatch.setattr(Tool, '_run', unavailable)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/execution_max_steps/parallel-pair.yaml'
    with pytest.raises(RuntimeError, match='host tool body unavailable'):
        callbacks(path)


def test_lifecycle_crosses_a_real_chain_run(monkeypatch):
    import pytest
    from langchain_core.runnables import RunnableLambda

    def unavailable(*args, **kwargs):
        raise RuntimeError('host chain unavailable')

    monkeypatch.setattr(RunnableLambda, 'invoke', unavailable)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/execution_max_steps/demo-math.yaml'
    with pytest.raises(RuntimeError, match='host chain unavailable'):
        callbacks(path)


def test_pending_and_lifecycle_cases_observe_host_execution():
    root = Path(__file__).resolve().parents[3]
    for case in ['execution_max_steps/parallel-pair.yaml', 'execution_max_steps/demo-math.yaml']:
        path = engine_source(root) / "conformance/policies" / case
        evidence = callbacks(path)
        check_case(path, evidence)
        assert evidence.not_applicable is None
        assert all(item.body_executed == (item.decision != "block") for item in evidence.observations)
        if "parallel-pair" in case:
            assert "output" not in evidence.observations[0].intended


def test_bound_gate_cases_preserve_named_calls():
    root = Path(__file__).resolve().parents[3]
    for name in ('bound-action.yaml', 'bound-parallel.yaml', 'bound-window.yaml'):
        path = engine_source(root) / 'conformance/policies/step_requires_gate' / name
        evidence = callbacks(path)
        assert evidence.not_applicable is None
        check_case(path, evidence)
