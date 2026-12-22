"""Late LangChain callbacks keep their task lineage until the root closes."""
from __future__ import annotations

import time
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError, KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine import KyvvuRunner


def _start_step(handler, kind, run_id, parent_run_id):
    if kind == "llm":
        handler.on_llm_start({"name": "model"}, ["prompt"], run_id=run_id, parent_run_id=parent_run_id)
    elif kind == "tool":
        handler.on_tool_start({"name": "lookup"}, "input", run_id=run_id, parent_run_id=parent_run_id)
    else:
        handler.on_retriever_start({"name": "search"}, "query", run_id=run_id, parent_run_id=parent_run_id)


@pytest.mark.parametrize("end", ["end", "error"])
@pytest.mark.parametrize("kind", ["llm", "tool", "retriever"])
def test_late_step_after_nested_chain_closes_uses_root(handler, end, kind):
    root, child, step = uuid4(), uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    handler.on_chain_start({"name": "child"}, {}, run_id=child, parent_run_id=root)
    if end == "end":
        handler.on_chain_end({}, run_id=child, parent_run_id=root)
    else:
        handler.on_chain_error(ValueError("child failed"), run_id=child, parent_run_id=root)

    handler.kv.runner.evaluate.reset_mock()
    _start_step(handler, kind, step, child)
    evaluated = handler.kv.runner.evaluate.call_args.args[0]
    assert evaluated.task_id == str(root)
    assert str(step) in handler.root_run_ids
    handler.on_chain_end({}, run_id=root)
    assert handler.root_run_ids == {}
    assert handler.runs_by_root == {}


@pytest.mark.parametrize("kind", ["llm", "tool", "retriever"])
def test_unknown_parent_refuses_step_without_evaluation(handler, caplog, kind):
    handler.kv.runner.evaluate.reset_mock()
    with pytest.raises(KyvvuConfigError, match="open task"):
        _start_step(handler, kind, uuid4(), uuid4())
    handler.kv.runner.evaluate.assert_not_called()
    assert "unknown or closed parent" in caplog.text
    assert handler.root_run_ids == {}


@pytest.mark.parametrize("closure", ["end", "error"])
def test_late_step_after_root_closes_is_refused(handler, closure):
    root, child = uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    handler.on_chain_start({"name": "child"}, {}, run_id=child, parent_run_id=root)
    if closure == "end":
        handler.on_chain_end({}, run_id=root)
    else:
        handler.on_chain_error(ValueError("root failed"), run_id=root)
    assert handler.root_run_ids == {}
    assert handler.runs_by_root == {}
    handler.kv.runner.evaluate.reset_mock()

    with pytest.raises(KyvvuConfigError, match="open task"):
        _start_step(handler, "llm", uuid4(), child)
    handler.kv.runner.evaluate.assert_not_called()


def test_unknown_parent_refuses_nested_chain_without_starting_task(handler, caplog):
    handler.kv.runner.evaluate.reset_mock()
    with pytest.raises(KyvvuConfigError, match="open task"):
        handler.on_chain_start({"name": "child"}, {}, run_id=uuid4(), parent_run_id=uuid4())
    handler.kv.runner.evaluate.assert_not_called()
    assert handler._chain_depth == {}
    assert handler.root_run_ids == {}
    assert "unknown or closed parent" in caplog.text


def test_late_model_counts_against_root_step_limit():
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="agent",
        agent_id="agent-001", risk_classification="high",
    )
    runner = KyvvuRunner(kv._settings)
    runner._engine.load_policies([{
        "id": 1,
        "name": "one model per task",
        "enforcement_point": "step_execution",
        "rule_type": "execution_max_steps",
        "params": {"kind": "step.model", "max_steps": 1},
        "severity": "critical",
        "enabled": True,
        "agent_id": None,
        "risk_classification": None,
    }])
    runner._policies_loaded_at = time.monotonic()
    runner._last_fetch_succeeded = True
    kv._runner = runner
    handler = KyvvuLangChainHandler(kv)
    root, child, first, late = uuid4(), uuid4(), uuid4(), uuid4()
    handler.on_chain_start({"name": "root"}, {}, run_id=root)
    handler.on_chain_start({"name": "child"}, {}, run_id=child, parent_run_id=root)
    _start_step(handler, "llm", first, child)
    handler.record_step(str(first), {"status": "success"})
    handler.on_chain_end({}, run_id=child, parent_run_id=root)

    with pytest.raises(KyvvuBlockedError):
        _start_step(handler, "llm", late, child)
