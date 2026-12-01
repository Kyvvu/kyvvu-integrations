"""The decorator uses the template captured in client settings."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest
import yaml

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu.schemas import Action, EvalResult
from kyvvu.templates import load
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate
from kyvvu._task_context import _current_task_id


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def test_decorated_step_uses_template_selected_when_settings_were_created(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    data = dict(load("decorator")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "model_call":
            rule["behavior"] = {**rule["behavior"], "step_name": "configured-model-step"}
    template = tmp_path / "decorator.yaml"
    template.write_text(yaml.safe_dump({**data, "rules": rules}))

    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(template))
    settings = KyvvuSettings(api_key="k", policies=[])
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    kv = Kyvvu(settings=settings, agent_id="ag-1")
    kv._runner = MagicMock()
    kv._runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv.start_task()

    @kv.step(kind="step.model")
    def call_model() -> str:
        return "answer"

    assert call_model() == "answer"
    assert kv.runner.evaluate.call_args_list[-1].args[0].step_name == "configured-model-step"


def test_decorated_step_uses_environment_template_without_a_settings_argument(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    data = dict(load("decorator")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "model_call":
            rule["behavior"] = {**rule["behavior"], "step_name": "environment-model-step"}
    template = tmp_path / "decorator.yaml"
    template.write_text(yaml.safe_dump({**data, "rules": rules}))
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(template))

    kv = Kyvvu(api_key="k", agent_id="ag-1", policies=[])
    kv._runner = MagicMock()
    kv._runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv.start_task()

    @kv.step(kind="step.model")
    def call_model() -> str:
        return "answer"

    assert call_model() == "answer"
    assert kv.runner.evaluate.call_args_list[-1].args[0].step_name == "environment-model-step"
    assert kv._settings.template_location == str(template)


def test_missing_template_captured_in_settings_names_the_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    missing = tmp_path / "missing-decorator.yaml"
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(missing))
    settings = KyvvuSettings(api_key="k")
    monkeypatch.delenv("KV_TEMPLATE_LOCATION")

    with pytest.raises(KyvvuConfigError, match=str(missing)):
        kv = Kyvvu(settings=settings, agent_id="ag-1")
        kv._runner = MagicMock()
        kv.start_task()

        @kv.step(kind="step.model")
        def call_model() -> str:
            return "answer"

        call_model()


def test_explicit_decorator_template_wins_over_configured_location(
    monkeypatch: pytest.MonkeyPatch, tmp_path,
) -> None:
    configured = tmp_path / "configured.yaml"
    configured.write_text(yaml.safe_dump(load("decorator")._data))
    data = dict(load("decorator")._data)
    rules = [dict(rule) for rule in data["rules"]]
    for rule in rules:
        if rule["id"] == "model_call":
            rule["behavior"] = {**rule["behavior"], "step_name": "explicit-model-step"}
    explicit = BehaviorTemplate({**data, "rules": rules})
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)

    settings = KyvvuSettings(api_key="k", policies=[], template_location=str(configured))
    kv = Kyvvu(settings=settings, agent_id="ag-1", template=explicit)
    kv._runner = MagicMock()
    kv._runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv.start_task()

    @kv.step(kind="step.model")
    def call_model() -> str:
        return "answer"

    assert call_model() == "answer"
    assert kv.runner.evaluate.call_args_list[-1].args[0].step_name == "explicit-model-step"


def test_decorator_uses_its_bundled_template_when_no_location_is_configured(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    settings = KyvvuSettings(api_key="k", policies=[], template_location=None)
    kv = Kyvvu(settings=settings, agent_id="ag-1")
    kv._runner = MagicMock()
    kv._runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv.start_task()

    @kv.step(kind="step.model")
    def call_model() -> str:
        return "answer"

    assert call_model() == "answer"
    assert kv.runner.evaluate.call_args_list[-1].args[0].step_name == "call_model"
