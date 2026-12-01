"""Simulate conditional edges -- different callback sequences produce valid flat traces."""
from __future__ import annotations

from unittest.mock import MagicMock

from kyvvu_engine.schemas import Action, EvalResult

from kyvvu.schemas import TASK_BOUNDARY_KINDS
from .conftest import run_id


def _step_only_types(handler: object) -> list[str]:
    """Extract step-level (non-task-lifecycle) types from evaluate calls."""
    runner: MagicMock = handler.kv.runner  # type: ignore[union-attr]
    return [
        call[0][0].kind.value
        for call in runner.evaluate.call_args_list
        if call[0][0].kind not in TASK_BOUNDARY_KINDS
    ]


def test_path_a_model_only(handler) -> None:  # type: ignore[no-untyped-def]
    """Conditional edge picks path A (LLM-only) -- valid flat trace."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "ConditionalGraph"},
        inputs={"input": "simple question"},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["answer directly"],
        run_id=llm,
        parent_run_id=root,
        metadata={"langgraph_node": "responder"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="42")]]),
        run_id=llm,
        parent_run_id=root,
    )
    handler.on_chain_end(
        outputs={"output": "42"},
        run_id=root,
        parent_run_id=None,
    )

    assert _step_only_types(handler) == ["step.model", "step.message"]


def test_path_b_model_plus_tool(handler) -> None:  # type: ignore[no-untyped-def]
    """Conditional edge picks path B (LLM + tool) -- valid flat trace."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm1 = run_id()
    tool = run_id()
    llm2 = run_id()

    handler.on_chain_start(
        serialized={"name": "ConditionalGraph"},
        inputs={"input": "complex question"},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["need tool"],
        run_id=llm1,
        parent_run_id=root,
        metadata={"langgraph_node": "router"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="use search")]]),
        run_id=llm1,
        parent_run_id=root,
    )

    handler.on_tool_start(
        serialized={"name": "search_web"},
        input_str="AI regulations",
        run_id=tool,
        parent_run_id=root,
        metadata={"langgraph_node": "tools"},
    )
    handler.on_tool_end(
        output="EU AI Act",
        run_id=tool,
        parent_run_id=root,
    )

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["summarize"],
        run_id=llm2,
        parent_run_id=root,
        metadata={"langgraph_node": "summarizer"},
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="Summary")]]),
        run_id=llm2,
        parent_run_id=root,
    )

    handler.on_chain_end(
        outputs={"output": "Summary"},
        run_id=root,
        parent_run_id=None,
    )

    assert _step_only_types(handler) == [
        "step.model",     # router
        "step.resource",  # search_web
        "step.model",     # summarizer
        "step.message",   # response out
    ]


def test_both_paths_trace_correct_node_names(handler) -> None:  # type: ignore[no-untyped-def]
    """Each path carries the correct node name in properties."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "gpt-4o"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
        metadata={"langgraph_node": "branch_a"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties["langgraph"]["node_name"] == "branch_a"
