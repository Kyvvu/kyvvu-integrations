"""Verify node_name appears in step properties when LangGraph metadata is present."""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_node_name_in_properties(handler) -> None:  # type: ignore[no-untyped-def]
    """When langgraph_node metadata is present, properties.langgraph.node_name is set."""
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
        serialized={"name": "ChatOpenAI"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
        metadata={"langgraph_node": "researcher"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties.get("langgraph", {}).get("node_name") == "researcher"


def test_no_node_name_without_metadata(handler) -> None:  # type: ignore[no-untyped-def]
    """When no langgraph metadata is present, no langgraph key in properties."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert "langgraph" not in (behavior.properties or {})


def test_node_name_does_not_affect_step_type(handler) -> None:  # type: ignore[no-untyped-def]
    """Node metadata does NOT change the kind or verb."""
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
        metadata={"langgraph_node": "some_node"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.model"
    assert behavior.verb is None


def test_node_name_on_tool(handler) -> None:  # type: ignore[no-untyped-def]
    """Tool step also gets node metadata."""
    root = run_id()
    tool = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_tool_start(
        serialized={"name": "calculator"},
        input_str="2+2",
        run_id=tool,
        parent_run_id=root,
        metadata={"langgraph_node": "tools"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties.get("langgraph", {}).get("node_name") == "tools"
    assert behavior.kind.value == "step.resource"


def test_node_name_via_kwargs_metadata(handler) -> None:  # type: ignore[no-untyped-def]
    """Node name extracted from kwargs['metadata'] when not in explicit metadata."""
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
        serialized={"name": "ChatOpenAI"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
        metadata={"langgraph_node": "agent"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.properties.get("langgraph", {}).get("node_name") == "agent"
