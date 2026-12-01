"""Evaluation failures must stop LangChain preflight callbacks."""
from __future__ import annotations

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError, PolicyLoadError
from kyvvu_engine.schemas import Action, EvalResult
from .conftest import run_id


def test_cold_start_policy_load_error_stops_chain_before_its_first_step(handler) -> None:
    """A real invalid local policy set must propagate through chain start."""
    handler.kv = Kyvvu(
        agent_id="agent-001",
        policies=[{
            "id": 1, "name": "unloadable-rule", "enforcement_point": "step_execution",
            "rule_type": "rule_that_does_not_exist", "params": {},
            "severity": "critical", "enabled": True,
        }],
        log_location="none",
    )

    with pytest.raises(PolicyLoadError, match="unloadable-rule"):
        handler.on_chain_start(
            serialized={"name": "Agent"}, inputs={}, run_id=run_id()
        )

    assert handler.kv._active_tasks == set()


def _start_step(handler, callback: str, root, step) -> None:
    if callback == "tool":
        handler.on_tool_start(
            serialized={"name": "search_web"}, input_str="query",
            run_id=step, parent_run_id=root,
        )
    elif callback == "llm":
        handler.on_llm_start(
            serialized={"name": "model"}, prompts=["query"],
            run_id=step, parent_run_id=root,
        )
    elif callback == "chat_model":
        handler.on_chat_model_start(
            serialized={"name": "model"}, messages=[["query"]],
            run_id=step, parent_run_id=root,
        )
    else:
        handler.on_retriever_start(
            serialized={"name": "search"}, query="query",
            run_id=step, parent_run_id=root,
        )


@pytest.mark.parametrize("callback", ["tool", "llm", "chat_model", "retriever"])
@pytest.mark.parametrize("error_type", [PolicyLoadError, RuntimeError])
def test_preflight_callbacks_propagate_policy_evaluation_errors(
    handler, callback: str, error_type: type[Exception],
) -> None:
    root, step = run_id(), run_id()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    handler.kv.runner.evaluate.reset_mock()
    handler.kv.runner.record.reset_mock()
    failure = error_type("policy evaluation failed")
    handler.kv.runner.evaluate.side_effect = failure

    try:
        with pytest.raises(error_type) as raised:
            _start_step(handler, callback, root, step)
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


@pytest.mark.parametrize("callback", ["tool", "llm"])
def test_preflight_callbacks_keep_allow_and_block_decisions(handler, callback: str) -> None:
    root = run_id()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    allowed_step = run_id()
    _start_step(handler, callback, root, allowed_step)
    handler.kv.runner.evaluate.assert_called()
    if callback == "tool":
        handler.on_tool_end(output="result", run_id=allowed_step, parent_run_id=root)
    else:
        from langchain_core.outputs import Generation, LLMResult
        handler.on_llm_end(
            response=LLMResult(generations=[[Generation(text="answer")]]),
            run_id=allowed_step, parent_run_id=root,
        )
    assert any(
        (call.args[0].output or {}).get("status") == "success"
        for call in handler.kv.runner.record.call_args_list
    )

    blocked_step = run_id()
    block = KyvvuBlockedError(
        EvalResult(action=Action.block, risk_score=1.0), step_name="blocked_step",
    )
    handler.kv.runner.evaluate.side_effect = block
    with pytest.raises(KyvvuBlockedError) as raised:
        _start_step(handler, callback, root, blocked_step)
    assert raised.value is block
