"""LangChain model callbacks preserve the invoked model and known provider."""

from __future__ import annotations

from uuid import uuid4

import pytest

from kyvvu_engine.schemas import Action, EvalResult


def _evaluate_model(
    handler, *, metadata=None, callback: str = "on_llm_start",
    model_kwargs: dict[str, object] | None = None,
):  # type: ignore[no-untyped-def]
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    options = {
        "serialized": {
            "name": "ChatOpenAI",
            "kwargs": {"model_name": "gpt-4o", **(model_kwargs or {})},
        },
        "run_id": uuid4(),
        "parent_run_id": root,
        "metadata": metadata,
    }
    if callback == "on_chat_model_start":
        handler.on_chat_model_start(messages=[["hello"]], **options)
    else:
        handler.on_llm_start(prompts=["hello"], **options)
    return handler.kv.runner.evaluate.call_args.args[0]


@pytest.mark.parametrize("callback", ["on_llm_start", "on_chat_model_start"])
def test_model_callback_records_invoked_id_and_framework_provider(handler, callback: str) -> None:  # type: ignore[no-untyped-def]
    step = _evaluate_model(handler, metadata={"ls_provider": "openai"}, callback=callback)
    assert step.properties["model"] == "gpt-4o"
    assert step.properties["provider"] == "openai"


def test_model_callback_omits_provider_when_framework_does_not_identify_it(handler) -> None:  # type: ignore[no-untyped-def]
    step = _evaluate_model(handler)
    assert step.properties["model"] == "gpt-4o"
    assert "provider" not in step.properties


@pytest.mark.parametrize("callback", ["on_llm_start", "on_chat_model_start"])
def test_model_callback_places_parameters_under_model_params(handler, callback: str) -> None:  # type: ignore[no-untyped-def]
    step = _evaluate_model(
        handler, callback=callback,
        model_kwargs={"temperature": 0.35, "max_tokens": 512},
    )
    assert str(step.properties["model_params"]["temperature"]) == "0.35"
    assert str(step.properties["model_params"]["max_tokens"]) == "512"
    assert step.properties["model"] == "gpt-4o"
    assert "temperature" not in step.properties
    assert "max_tokens" not in step.properties


def test_legacy_model_metadata_cannot_replace_string_identity(handler) -> None:  # type: ignore[no-untyped-def]
    metadata = {
        "ls_provider": "openai",
        "kyvvu": {
            "model": {"name": "forged-model", "provider": "forged-provider"},
            "data": {"classification": "financial"},
        },
    }
    step = _evaluate_model(handler, metadata=metadata)
    assert step.properties["model"] == "gpt-4o"
    assert step.properties["provider"] == "openai"
    assert step.properties["data"]["classification"] == "financial"
