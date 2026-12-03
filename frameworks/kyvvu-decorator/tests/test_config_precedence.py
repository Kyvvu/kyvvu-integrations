"""Tests for configuration precedence: kwarg > env var > .env > default."""
from __future__ import annotations

import pytest

from tests.template_helpers import covering_yaml

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu_templates import BehaviorTemplate


class TestKwargOverridesEnvVar:

    def test_api_key_kwarg_wins(self, monkeypatch):
        monkeypatch.setenv("KV_API_KEY", "env-key")
        kv = Kyvvu(api_key="kwarg-key")
        assert kv._settings.api_key == "kwarg-key"

    def test_api_url_kwarg_wins(self, monkeypatch):
        monkeypatch.setenv("KV_API_URL", "http://env")
        kv = Kyvvu(api_url="http://kwarg")
        assert kv._settings.api_url == "http://kwarg"


class TestDefaults:

    def test_default_template_is_decorator(self, monkeypatch):
        monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
        kv = Kyvvu(api_key="k")
        assert kv._template.name == "decorator"


class TestTemplateResolution:

    def test_env_var_template_loads(self, tmp_path, monkeypatch):
        yaml_file = tmp_path / "env.yaml"
        yaml_file.write_text(covering_yaml("from-env"))
        monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(yaml_file))
        kv = Kyvvu(api_key="k")
        assert kv._template.name == "from-env"

    def test_env_var_missing_file_raises(self, monkeypatch):
        monkeypatch.setenv("KV_TEMPLATE_LOCATION", "/nonexistent.yaml")
        with pytest.raises(KyvvuConfigError, match="non-existent file"):
            Kyvvu(api_key="k")

    def test_kwarg_template_overrides_env_var(self, tmp_path, monkeypatch):
        env_file = tmp_path / "env.yaml"
        env_file.write_text(covering_yaml("from-env"))
        monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(env_file))

        kwarg_file = tmp_path / "kwarg.yaml"
        kwarg_file.write_text(covering_yaml("from-kwarg"))
        custom = BehaviorTemplate.from_path(kwarg_file)

        kv = Kyvvu(api_key="k", template=custom)
        assert kv._template.name == "from-kwarg"

    def test_no_kwarg_no_env_uses_builtin(self, monkeypatch):
        monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
        kv = Kyvvu(api_key="k")
        assert kv._template.name == "decorator"


class TestEnvironmentPrecedence:
    """environment selection: argument, then KV_ENVIRONMENT, then ``production`` everywhere."""

    def test_env_var_without_argument_is_used(self, monkeypatch):
        monkeypatch.setenv("KV_ENVIRONMENT", "staging")
        kv = Kyvvu(agent_key="a", agent_id="a")
        assert kv._settings.environment == "staging"

    def test_explicit_argument_beats_env_var(self, monkeypatch):
        monkeypatch.setenv("KV_ENVIRONMENT", "staging")
        kv = Kyvvu(agent_key="a", agent_id="a", environment="development")
        assert kv._settings.environment == "development"

    def test_neither_set_is_production_for_both_entry_points(self, monkeypatch):
        from kyvvu_engine import KyvvuSettings

        monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
        assert Kyvvu(agent_key="a", agent_id="a")._settings.environment == "production"
        assert KyvvuSettings().environment == "production"

    def test_registration_payload_default_is_production(self):
        from kyvvu.schemas import AgentRegistrationPayload

        assert AgentRegistrationPayload(agent_key="a").environment == "production"

    def test_the_resolved_value_reaches_the_eval_context(self, monkeypatch):
        monkeypatch.setenv("KV_ENVIRONMENT", "staging")
        kv = Kyvvu(agent_key="a", agent_id="a")
        assert kv.make_eval_context("a", "t").environment == "staging"
        monkeypatch.delenv("KV_ENVIRONMENT")
        kv = Kyvvu(agent_key="a", agent_id="a")
        assert kv.make_eval_context("a", "t").environment == "production"
