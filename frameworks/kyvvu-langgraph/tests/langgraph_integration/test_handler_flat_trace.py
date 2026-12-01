"""KEY TEST: Multi-node LangGraph graph produces a correct flat behavioral trace.

Simulates a 3-node graph (router -> researcher -> writer) by firing callbacks
with different ``metadata.langgraph_node`` values. Verifies the output is a
flat trace: task.start -> step.model -> step.resource -> step.model -> task.end.
No node-transition pseudo-steps.
"""
from __future__ import annotations

from kyvvu_engine.schemas import Action, EvalResult

from kyvvu.schemas import TASK_BOUNDARY_KINDS
from .conftest import run_id


def _step_only_types(handler: object) -> list[str]:
    """Extract step-level (non-task-lifecycle) types from evaluate calls."""
    from unittest.mock import MagicMock
    runner: MagicMock = handler.kv.runner  # type: ignore[union-attr]
    return [
        call[0][0].kind.value
        for call in runner.evaluate.call_args_list
        if call[0][0].kind not in TASK_BOUNDARY_KINDS
    ]


def test_multi_node_flat_trace(handler) -> None:  # type: ignore[no-untyped-def]
    """3-node graph produces flat step trace: model, resource, model, message."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm1 = run_id()
    tool1 = run_id()
    llm2 = run_id()

    # 1. Top-level chain start -> task.start + step.message GET
    handler.on_chain_start(
        serialized={"name": "StateGraph"},
        inputs={"input": "research topic"},
        run_id=root,
        parent_run_id=None,
    )

    # Reset mock to count only post-start evaluations
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # 2. Router node -- LLM call (step.model)
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["Route this request"],
        run_id=llm1,
        parent_run_id=root,
        metadata={"langgraph_node": "router"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="researcher")]]),
        run_id=llm1,
        parent_run_id=root,
    )

    # 3. Researcher node -- tool call (step.resource)
    handler.on_tool_start(
        serialized={"name": "search_web"},
        input_str="AI governance",
        run_id=tool1,
        parent_run_id=root,
        metadata={"langgraph_node": "researcher"},
    )
    handler.on_tool_end(
        output="Results about AI governance",
        run_id=tool1,
        parent_run_id=root,
    )

    # 4. Writer node -- LLM call (step.model)
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["Write summary"],
        run_id=llm2,
        parent_run_id=root,
        metadata={"langgraph_node": "writer"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="Summary complete")]]),
        run_id=llm2,
        parent_run_id=root,
    )

    # 5. Chain end -> step.message POST + task.end
    handler.on_chain_end(
        outputs={"output": "Done"},
        run_id=root,
        parent_run_id=None,
    )

    # Verify flat trace -- step-level behaviors only (excludes task.end)
    step_types = _step_only_types(handler)
    assert step_types == [
        "step.model",
        "step.resource",
        "step.model",
        "step.message",
    ]


def test_single_node_flat_trace(handler) -> None:  # type: ignore[no-untyped-def]
    """Single-node graph produces same flat trace as vanilla LangChain."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "SimpleGraph"},
        inputs={"query": "hello"},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["hello"],
        run_id=llm,
        parent_run_id=root,
        metadata={"langgraph_node": "agent"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="hi")]]),
        run_id=llm,
        parent_run_id=root,
    )
    handler.on_chain_end(
        outputs={"output": "hi"},
        run_id=root,
        parent_run_id=None,
    )

    step_types = _step_only_types(handler)
    assert step_types == ["step.model", "step.message"]
