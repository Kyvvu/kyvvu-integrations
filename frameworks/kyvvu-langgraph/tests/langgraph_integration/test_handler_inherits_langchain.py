"""Verify LangGraph handler passes critical LangChain scenarios.

The LangGraph handler inherits from KyvvuLangChainHandler, so all
LangChain callback scenarios should work identically.
"""
from __future__ import annotations

import pytest

from .conftest import run_id

from kyvvu_engine.io.runner import KyvvuRunner
from kyvvu_engine.io.settings import KyvvuSettings
from kyvvu_engine.schemas import Action, EvalResult


def test_llm_start_end(handler) -> None:  # type: ignore[no-untyped-def]
    """LLM start/end produces step.model (same as LangChain handler)."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"},
        inputs={"input": "test"},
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
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="result")]]),
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.model"
    handler.kv.runner.record.assert_called_once()


def test_tool_start_end(handler) -> None:  # type: ignore[no-untyped-def]
    """Tool start/end produces step.resource (same as LangChain handler)."""
    root = run_id()
    tool = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"},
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
    )
    handler.on_tool_end(
        output="4",
        run_id=tool,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.resource"


def test_retriever_start_end(handler) -> None:  # type: ignore[no-untyped-def]
    """Retriever start/end produces step.resource GET."""
    root = run_id()
    ret = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_retriever_start(
        serialized={"name": "chroma"},
        query="search query",
        run_id=ret,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.resource"
    assert behavior.verb is not None
    assert behavior.verb.value == "GET"


def test_chain_lifecycle(handler) -> None:  # type: ignore[no-untyped-def]
    """Full chain lifecycle: start → end produces task.start then task.end."""
    root = run_id()

    handler.on_chain_start(
        serialized={"name": "MyChain"},
        inputs={"input": "test"},
        run_id=root,
        parent_run_id=None,
    )
    handler.on_chain_end(
        outputs={"output": "done"},
        run_id=root,
        parent_run_id=None,
    )

    assert str(root) in handler.ended_tasks


@pytest.mark.parametrize("fails", [False, True], ids=["completed", "failed"])
def test_langgraph_task_markers_export_without_action_id(handler, fails: bool) -> None:  # type: ignore[no-untyped-def]
    root = run_id()
    handler.on_chain_start({"name": "MyChain"}, {"input": "test"}, run_id=root)
    if fails:
        handler.on_chain_error(RuntimeError("crash"), run_id=root)
    else:
        handler.on_chain_end({"output": "done"}, run_id=root)

    recorded = [call.args[0] for call in handler.kv.runner.record.call_args_list]
    markers = [step for step in recorded if step.kind.value.startswith("task.")]
    assert {step.kind.value for step in markers} == {
        "task.start", "task.error" if fails else "task.end",
    }
    exporter = KyvvuRunner(settings=KyvvuSettings(policies=[], log_location="none"))
    assert all("action_id" not in wire for wire in exporter._build_step_dicts(markers))


def test_nested_llm_uses_root_task_id(handler) -> None:  # type: ignore[no-untyped-def]
    """Nested LLM call resolves to root task_id (same as LangChain handler)."""
    root = run_id()
    sub = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Agent"},
        inputs={"input": "x"},
        run_id=root,
        parent_run_id=None,
    )
    handler.on_chain_start(
        serialized={"name": "Sub"},
        inputs={},
        run_id=sub,
        parent_run_id=root,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["x"],
        run_id=llm,
        parent_run_id=sub,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.task_id == str(root)


def test_llm_error_recorded(handler) -> None:  # type: ignore[no-untyped-def]
    """LLM error is recorded with failed status."""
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
        prompts=["fail"],
        run_id=llm,
        parent_run_id=root,
    )
    handler.on_llm_error(
        error=RuntimeError("LLM failed"),
        run_id=llm,
        parent_run_id=root,
    )

    handler.kv.runner.record.assert_called_once()
    recorded = handler.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "failed"
