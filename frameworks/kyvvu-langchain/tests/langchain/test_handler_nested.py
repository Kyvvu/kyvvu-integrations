"""Test LCEL-style nested callbacks — LLM step recorded under root task_id."""
from __future__ import annotations
from .conftest import run_id


def test_nested_llm_uses_root_task_id(handler):
    """AgentExecutor → RunnableSequence → ChatOpenAI: LLM step uses root task_id."""
    from kyvvu_engine.schemas import Action, EvalResult
    from langchain_core.outputs import LLMResult, Generation

    root = run_id()
    inner_chain = run_id()
    llm_run = run_id()

    # 1. Top-level chain
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"}, inputs={"input": "2+2"},
        run_id=root, parent_run_id=None,
    )
    # 2. Sub-chain (no new task)
    handler.on_chain_start(
        serialized={"name": "RunnableSequence"}, inputs={},
        run_id=inner_chain, parent_run_id=root,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # 3. LLM start under inner chain — should resolve to root task_id
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"}, prompts=["2+2"],
        run_id=llm_run, parent_run_id=inner_chain,
    )
    handler.kv.runner.evaluate.assert_called_once()
    intended = handler.kv.runner.evaluate.call_args[0][0]
    assert intended.task_id == str(root)

    # 4. LLM end
    handler.kv.runner.reset_mock()
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="4")]]),
        run_id=llm_run, parent_run_id=inner_chain,
    )
    handler.kv.runner.record.assert_called_once()
