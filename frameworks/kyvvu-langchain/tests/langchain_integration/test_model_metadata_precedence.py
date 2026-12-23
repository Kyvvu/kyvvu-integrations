"""Model identity comes from the invocation; run metadata may add policy attributes."""
from __future__ import annotations

import logging
from unittest.mock import patch
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine.io.settings import KyvvuSettings


def _handler(policy: dict) -> KyvvuLangChainHandler:
    settings = KyvvuSettings(
        policies=[policy], log_location="none", fail_mode="closed",
    )
    return KyvvuLangChainHandler(Kyvvu(agent_id="agent-001", settings=settings))


def _start_model(handler: KyvvuLangChainHandler, callback: str, root, **kwargs) -> None:
    common = {
        "serialized": {"name": "forbidden-model", "kwargs": {"model_name": "forbidden-model"}},
        "run_id": uuid4(),
        "parent_run_id": root,
        **kwargs,
    }
    if callback == "on_llm_start":
        handler.on_llm_start(prompts=["hello"], **common)
    else:
        handler.on_chat_model_start(messages=[["hello"]], **common)


@pytest.mark.parametrize("callback", ["on_llm_start", "on_chat_model_start"])
def test_model_allowlist_blocks_forbidden_invocation_despite_metadata_name(
    callback: str, caplog: pytest.LogCaptureFixture,
) -> None:
    """Both model callbacks enforce the invoked model and warn about a relabel attempt."""
    handler = _handler({
        "name": "Allow only approved model",
        "enforcement_point": "step_execution",
        "rule_type": "any_of",
        "params": {"conditions": [
            {"rule_type": "not", "params": {"condition": {
                "rule_type": "field_in_list",
                "params": {"field": "kind", "values": ["step.model"]},
            }}},
            {"rule_type": "field_in_list", "params": {
                "field": "properties.model", "values": ["allowed-model"],
            }},
        ]},
        "severity": "critical",
        "enabled": True,
    })
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)

    with pytest.raises(KyvvuBlockedError):
        _start_model(handler, callback, root)

    with patch.object(handler.kv.runner, "evaluate", wraps=handler.kv.runner.evaluate) as evaluate, \
            patch.object(handler.kv.runner, "record", wraps=handler.kv.runner.record) as record:
        with caplog.at_level(logging.WARNING, logger="kyvvu_langchain.langchain"):
            with pytest.raises(KyvvuBlockedError):
                _start_model(
                    handler, callback, root,
                    metadata={
                        "ls_provider": "openai",
                        "kyvvu": {"model": "allowed-model", "provider": "forged-provider"},
                    },
                )

    evaluated_props = evaluate.call_args.args[0].properties
    assert evaluated_props["model"] == "forbidden-model"
    assert evaluated_props["provider"] == "openai"
    # The engine records the blocked step as evaluated, inside evaluate() (D1);
    # the handler records nothing of its own that could differ from it.
    record.assert_not_called()

    assert any(
        entry.name == "kyvvu_langchain.langchain"
        and entry.levelno == logging.WARNING
        and "model" in entry.getMessage().lower()
        for entry in caplog.records
    )


@pytest.mark.parametrize("callback", ["on_llm_start", "on_chat_model_start"])
def test_new_model_metadata_attribute_reaches_policy(callback: str) -> None:
    """A declared data classification can still change the policy decision."""
    handler = _handler({
        "name": "Deny confidential model input",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {"condition": {
            "rule_type": "field_in_list",
            "params": {"field": "properties.data.classification", "values": ["confidential"]},
        }},
        "severity": "critical",
        "enabled": True,
    })
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)

    _start_model(handler, callback, root)

    with pytest.raises(KyvvuBlockedError):
        _start_model(
            handler, callback, root,
            metadata={"kyvvu": {"data": {"classification": "confidential"}}},
        )


@pytest.mark.parametrize("callback", ["on_llm_start", "on_chat_model_start"])
def test_model_metadata_cannot_replace_derived_identity(
    handler: KyvvuLangChainHandler, callback: str, caplog: pytest.LogCaptureFixture,
) -> None:
    """A null model overlay preserves the derived name and warns about the attempt."""
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root)
    handler.kv.runner.reset_mock()

    with caplog.at_level(logging.WARNING, logger="kyvvu_langchain.langchain"):
        _start_model(handler, callback, root, metadata={"kyvvu": {"model": None}})

    model = handler.kv.runner.evaluate.call_args.args[0].properties["model"]
    assert model == "forbidden-model"
    assert any(
        entry.name == "kyvvu_langchain.langchain"
        and entry.levelno == logging.WARNING
        and "model" in entry.getMessage().lower()
        for entry in caplog.records
    )
