"""Verify model name extraction from various LangChain provider formats."""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_model_name_from_openai_kwargs(handler) -> None:  # type: ignore[no-untyped-def]
    """langchain-openai puts model name in serialized.kwargs.model_name."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"}, inputs={},
        run_id=root, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={
            "name": "ChatOpenAI",
            "kwargs": {"model_name": "gpt-4o-mini"},
        },
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.step_name == "gpt-4o-mini"


def test_model_name_from_anthropic_kwargs(handler) -> None:  # type: ignore[no-untyped-def]
    """langchain-anthropic puts model name in serialized.kwargs.model."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"}, inputs={},
        run_id=root, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={
            "name": "ChatAnthropic",
            "kwargs": {"model": "claude-sonnet-4-20250514"},
        },
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.step_name == "claude-sonnet-4-20250514"


def test_model_name_from_invocation_params(handler) -> None:  # type: ignore[no-untyped-def]
    """Fallback: model name from invocation_params.model_name."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"}, inputs={},
        run_id=root, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "SomeLLM", "kwargs": {}},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
        invocation_params={"model_name": "custom-model-v2"},
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.step_name == "custom-model-v2"


def test_model_name_fallback_to_serialized_name(handler) -> None:  # type: ignore[no-untyped-def]
    """Final fallback: serialized.name when no kwargs.model_name or kwargs.model."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"}, inputs={},
        run_id=root, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_llm_start(
        serialized={"name": "CustomLLM"},
        prompts=["test"],
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.step_name == "CustomLLM"


def test_model_name_chat_model_start(handler) -> None:  # type: ignore[no-untyped-def]
    """on_chat_model_start delegates to on_llm_start and extracts model name."""
    root = run_id()
    llm = run_id()

    handler.on_chain_start(
        serialized={"name": "Chain"}, inputs={},
        run_id=root, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chat_model_start(
        serialized={
            "name": "ChatAnthropic",
            "kwargs": {"model": "claude-opus-4-20250514"},
        },
        messages=[[{"role": "user", "content": "test"}]],
        run_id=llm,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.step_name == "claude-opus-4-20250514"
