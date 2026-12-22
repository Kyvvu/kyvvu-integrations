"""Test LCEL / RunnableSequence callback sequences produce correct traces."""
from __future__ import annotations

from kyvvu_engine.schemas import Action, EvalResult

from kyvvu.schemas import TASK_BOUNDARY_KINDS
from .conftest import run_id


def test_lcel_runnable_sequence_trace(handler) -> None:  # type: ignore[no-untyped-def]
    """LCEL RunnableSequence produces: task.start, message.GET, model, message.POST, task.end."""
    from langchain_core.outputs import Generation, LLMResult

    root = run_id()
    inner = run_id()
    llm = run_id()

    # LCEL chains emit serialized.id with RunnableSequence
    handler.on_chain_start(
        serialized={
            "name": "RunnableSequence",
            "id": ["langchain", "schema", "runnable", "RunnableSequence"],
        },
        inputs={"input": "hello"},
        run_id=root,
        parent_run_id=None,
    )

    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Inner chain (sub-chain, not a new task)
    handler.on_chain_start(
        serialized={
            "name": "RunnableParallel",
            "id": ["langchain", "schema", "runnable", "RunnableParallel"],
        },
        inputs={},
        run_id=inner,
        parent_run_id=root,
    )

    # LLM call inside LCEL
    handler.on_llm_start(
        serialized={"name": "ChatOpenAI", "kwargs": {"model_name": "gpt-4o"}},
        prompts=["hello"],
        run_id=llm,
        parent_run_id=inner,
    )
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="hi")]]),
        run_id=llm,
        parent_run_id=inner,
    )

    # Inner chain end
    handler.on_chain_end(
        outputs={},
        run_id=inner,
        parent_run_id=root,
    )

    # Top-level chain end
    handler.on_chain_end(
        outputs={"output": "hi"},
        run_id=root,
        parent_run_id=None,
    )

    step_types = [
        call[0][0].kind.value
        for call in handler.kv.runner.evaluate.call_args_list
        if call[0][0].kind not in TASK_BOUNDARY_KINDS
    ]
    # Expected: model (LLM), message.POST (response out)
    assert step_types == ["step.model", "step.message"]


def test_lcel_task_id_resolves_correctly(handler) -> None:  # type: ignore[no-untyped-def]
    """LLM step inside LCEL chain resolves to root task_id."""
    root = run_id()
    inner = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={
            "name": "RunnableSequence",
            "id": ["langchain", "schema", "runnable", "RunnableSequence"],
        },
        inputs={"input": "test"},
        run_id=root,
        parent_run_id=None,
    )

    handler.on_chain_start(
        serialized={"name": "ChatPromptTemplate"},
        inputs={},
        run_id=inner,
        parent_run_id=root,
    )

    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "ChatOpenAI"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=inner,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.task_id == str(root)
