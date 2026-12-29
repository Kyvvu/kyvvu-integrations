"""LangChain callback steps use the template captured in settings."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest
import yaml

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu.templates import load
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate
from kyvvu_langchain import KyvvuLangChainHandler


def test_chain_start_uses_template_selected_when_settings_were_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    data = dict(load("langchain")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "chain_start":
            rule["behavior"] = {"kind": "task.start", "step_name": "configured-chain-step"}
    template = tmp_path / "langchain.yaml"
    template.write_text(yaml.safe_dump({**data, "rules": rules}, sort_keys=False))

    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(template))
    settings = KyvvuSettings(api_key="k")
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    KyvvuLangChainHandler(kv).on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "configured-chain-step" in recorded


def test_missing_handler_template_captured_in_settings_names_the_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    missing = tmp_path / "missing-langchain.yaml"
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(missing))
    settings = KyvvuSettings(api_key="k")
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    with pytest.raises(KyvvuConfigError, match=str(missing)):
        KyvvuLangChainHandler(kv).on_chain_start({"name": "Agent"}, {}, run_id=uuid4())


def test_explicit_handler_template_wins_over_configured_location(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    configured = tmp_path / "configured.yaml"
    configured.write_text(yaml.safe_dump(load("langchain")._data, sort_keys=False))
    data = dict(load("langchain")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "chain_start":
            rule["behavior"] = {"kind": "task.start", "step_name": "explicit-chain-step"}
    explicit = BehaviorTemplate({**data, "rules": rules})
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)

    settings = KyvvuSettings(api_key="k", template_location=str(configured))
    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    KyvvuLangChainHandler(kv, template=explicit).on_chain_start(
        {"name": "Agent"}, {}, run_id=uuid4()
    )
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "explicit-chain-step" in recorded


def test_handler_uses_its_bundled_template_when_no_location_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    settings = KyvvuSettings(api_key="k", template_location=None)
    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    KyvvuLangChainHandler(kv).on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "Agent" in recorded
