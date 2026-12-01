"""Simulate callbacks from parallel nodes — each maps to correct behavior.

NOTE: In a real LangGraph parallel execution, callback ordering is
non-deterministic. This test verifies that interleaved callbacks from
different nodes each produce the correct step type and node metadata,
regardless of arrival order.
"""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_interleaved_parallel_callbacks(handler) -> None:  # type: ignore[no-untyped-def]
    """Interleaved callbacks from two parallel nodes produce correct behaviors."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm_a = run_id()
    llm_b = run_id()

    handler.on_chain_start(
        serialized={"name": "ParallelGraph"},
        inputs={"input": "parallel test"},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Node A starts
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["node A prompt"],
        run_id=llm_a,
        parent_run_id=root,
        metadata={"langgraph_node": "node_a"},
    )

    # Node B starts (before A finishes — interleaved)
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["node B prompt"],
        run_id=llm_b,
        parent_run_id=root,
        metadata={"langgraph_node": "node_b"},
    )

    # Node B finishes first
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="B result")]]),
        run_id=llm_b,
        parent_run_id=root,
    )

    # Node A finishes second
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="A result")]]),
        run_id=llm_a,
        parent_run_id=root,
    )

    # Both should be step.model
    calls = handler.kv.runner.evaluate.call_args_list
    assert len(calls) == 2

    behavior_a = calls[0][0][0]
    behavior_b = calls[1][0][0]

    assert behavior_a.kind.value == "step.model"
    assert behavior_b.kind.value == "step.model"

    # Each has the correct node name
    assert behavior_a.properties["langgraph"]["node_name"] == "node_a"
    assert behavior_b.properties["langgraph"]["node_name"] == "node_b"


def test_parallel_tool_and_llm(handler) -> None:  # type: ignore[no-untyped-def]
    """Parallel tool + LLM nodes produce distinct step types."""
    root = run_id()
    tool_run = run_id()
    llm_run = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Tool starts
    handler.on_tool_start(
        serialized={"name": "search_web"},
        input_str="query",
        run_id=tool_run,
        parent_run_id=root,
        metadata={"langgraph_node": "researcher"},
    )

    # LLM starts in parallel
    handler.on_llm_start(
        serialized={"name": "gpt-4o"},
        prompts=["generate"],
        run_id=llm_run,
        parent_run_id=root,
        metadata={"langgraph_node": "writer"},
    )

    calls = handler.kv.runner.evaluate.call_args_list
    step_types = [call[0][0].kind.value for call in calls]

    assert "step.resource" in step_types
    assert "step.model" in step_types
