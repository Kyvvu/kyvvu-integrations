"""CrewAI listener steps use the template captured in settings."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import yaml

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu.templates import load
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate
from kyvvu_crewai import KyvvuCrewAIListener


def test_crew_start_uses_template_selected_when_settings_were_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    data = dict(load("crewai")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "crew_kickoff_started":
            rule["behavior"] = {"kind": "task.start", "step_name": "configured-crew-step"}
    template = tmp_path / "crewai.yaml"
    template.write_text(yaml.safe_dump({**data, "rules": rules}, sort_keys=False))

    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(template))
    settings = KyvvuSettings(api_key="k")
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    listener = KyvvuCrewAIListener(kv)
    listener.emit_task_start({"event": "crew_kickoff_started", "name": "crew"})
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "configured-crew-step" in recorded


def test_missing_listener_template_captured_in_settings_names_the_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    missing = tmp_path / "missing-crewai.yaml"
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(missing))
    settings = KyvvuSettings(api_key="k")
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    with pytest.raises(KyvvuConfigError, match=str(missing)):
        KyvvuCrewAIListener(kv).emit_task_start({"event": "crew_kickoff_started", "name": "crew"})


def test_explicit_listener_template_wins_over_configured_location(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    configured = tmp_path / "configured.yaml"
    configured.write_text(yaml.safe_dump(load("crewai")._data, sort_keys=False))
    data = dict(load("crewai")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "crew_kickoff_started":
            rule["behavior"] = {"kind": "task.start", "step_name": "explicit-crew-step"}
    explicit = BehaviorTemplate({**data, "rules": rules})
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)

    settings = KyvvuSettings(api_key="k", template_location=str(configured))
    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    KyvvuCrewAIListener(kv, template=explicit).emit_task_start(
        {"event": "crew_kickoff_started", "name": "crew"}
    )
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "explicit-crew-step" in recorded


def test_listener_uses_its_bundled_template_when_no_location_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    settings = KyvvuSettings(api_key="k", template_location=None)
    kv = Kyvvu(settings=settings, agent_id="ag-1", template=None)
    kv._runner = MagicMock()
    KyvvuCrewAIListener(kv).emit_task_start(
        {"event": "crew_kickoff_started", "name": "crew"}
    )
    recorded = [call.args[0].step_name for call in kv._runner.record.call_args_list]
    assert "crew" in recorded
