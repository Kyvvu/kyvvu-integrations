"""Evaluation failures must stop LangGraph preflight callbacks."""
from __future__ import annotations

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError, PolicyLoadError
from kyvvu_engine.schemas import Action, EvalResult
from .conftest import run_id


def test_cold_start_policy_load_error_stops_graph_before_its_first_node(handler) -> None:
    """A graph start propagates a real policy-load failure from a cold runner."""
    handler.kv = Kyvvu(
        agent_id="agent-lg-001",
        policies=[{
            "id": 1, "name": "unloadable-rule", "enforcement_point": "step_execution",
            "rule_type": "rule_that_does_not_exist", "params": {},
            "severity": "critical", "enabled": True,
        }],
        log_location="none",
    )

    with pytest.raises(PolicyLoadError, match="unloadable-rule"):
        handler.on_chain_start(
            serialized={"name": "Graph"}, inputs={}, run_id=run_id()
        )

    assert handler.kv._active_tasks == set()


@pytest.mark.parametrize("callback", ["tool", "llm"])
@pytest.mark.parametrize("error_type", [PolicyLoadError, RuntimeError])
def test_graph_tool_and_model_callbacks_propagate_policy_evaluation_errors(
    handler, callback: str, error_type: type[Exception],
) -> None:
    root, step = run_id(), run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root)
    handler.kv.runner.evaluate.reset_mock()
    handler.kv.runner.record.reset_mock()
    failure = error_type("policy evaluation failed")
    handler.kv.runner.evaluate.side_effect = failure

    try:
        with pytest.raises(error_type) as raised:
            if callback == "tool":
                handler.on_tool_start(
                    serialized={"name": "search_web"}, input_str="query",
                    run_id=step, parent_run_id=root, metadata={"langgraph_node": "tools"},
                )
            else:
                handler.on_llm_start(
                    serialized={"name": "model"}, prompts=["query"],
                    run_id=step, parent_run_id=root, metadata={"langgraph_node": "model"},
                )
        assert raised.value is failure
        handler.kv.runner.evaluate.assert_called_once()
        handler.kv.runner.record.assert_called_once()
        recorded = handler.kv.runner.record.call_args.args[0]
        assert recorded.output == {
            "status": "failed", "error": str(failure),
            "error_type": error_type.__name__,
        }
    finally:
        if callback == "tool":
            handler.exit_tool(str(step))


@pytest.mark.parametrize("error_type", [PolicyLoadError, RuntimeError])
def test_interrupt_gate_propagates_policy_evaluation_errors(
    handler, error_type: type[Exception],
) -> None:
    from langgraph.errors import GraphInterrupt

    root = run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root)
    handler.kv.runner.evaluate.reset_mock()
    handler.kv.runner.record.reset_mock()
    failure = error_type("gate evaluation failed")
    handler.kv.runner.evaluate.side_effect = failure

    with pytest.raises(error_type) as raised:
        handler.on_chain_error(GraphInterrupt("approval needed"), run_id=root)
    assert raised.value is failure
    handler.kv.runner.evaluate.assert_called_once()
    handler.kv.runner.record.assert_called_once()
    recorded = handler.kv.runner.record.call_args.args[0]
    assert recorded.output == {
        "status": "failed", "error": str(failure),
        "error_type": error_type.__name__,
    }


@pytest.mark.parametrize("callback", ["tool", "llm"])
def test_graph_tool_and_model_callbacks_keep_allow_and_block_decisions(
    handler, callback: str,
) -> None:
    root = run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root)
    allowed_step = run_id()
    if callback == "tool":
        handler.on_tool_start(
            serialized={"name": "search_web"}, input_str="query",
            run_id=allowed_step, parent_run_id=root,
        )
        handler.on_tool_end(output="result", run_id=allowed_step, parent_run_id=root)
    else:
        from langchain_core.outputs import Generation, LLMResult
        handler.on_llm_start(
            serialized={"name": "model"}, prompts=["query"],
            run_id=allowed_step, parent_run_id=root,
        )
        handler.on_llm_end(
            response=LLMResult(generations=[[Generation(text="answer")]]),
            run_id=allowed_step, parent_run_id=root,
        )
    assert any(
        (call.args[0].output or {}).get("status") == "success"
        for call in handler.kv.runner.record.call_args_list
    )

    block = KyvvuBlockedError(
        EvalResult(action=Action.block, risk_score=1.0), step_name="blocked_step",
    )
    handler.kv.runner.evaluate.side_effect = block
    blocked_step = run_id()
    with pytest.raises(KyvvuBlockedError) as raised:
        if callback == "tool":
            handler.on_tool_start(
                serialized={"name": "search_web"}, input_str="query",
                run_id=blocked_step, parent_run_id=root,
            )
        else:
            handler.on_llm_start(
                serialized={"name": "model"}, prompts=["query"],
                run_id=blocked_step, parent_run_id=root,
            )
    assert raised.value is block
