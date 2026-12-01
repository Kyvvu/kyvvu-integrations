"""Tests for decorator template resolution order."""
from __future__ import annotations

import pytest

from tests.template_helpers import covering_yaml

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu_templates import BehaviorTemplate


def test_explicit_template_kwarg_wins(tmp_path):
    """Template kwarg takes highest priority."""
    yaml_file = tmp_path / "custom.yaml"
    yaml_file.write_text(
        "name: custom\nversion: '1.0'\nrules:\n"
        "  - id: fallback\n    match: {}\n    behavior:\n      kind: step.unknown\n"
    )
    custom = BehaviorTemplate.from_path(yaml_file)
    kv = Kyvvu(api_key="k", template=custom)
    assert kv._template.name == "custom"


def test_env_var_overrides_builtin(tmp_path, monkeypatch):
    """KV_TEMPLATE_LOCATION env var overrides built-in template."""
    yaml_file = tmp_path / "env.yaml"
    yaml_file.write_text(
        "name: from-env\nversion: '1.0'\nrules:\n"
        "  - id: fallback\n    match: {}\n    behavior:\n      kind: step.unknown\n"
    )
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(yaml_file))
    kv = Kyvvu(api_key="k")
    assert kv._template.name == "from-env"


def test_builtin_used_when_no_kwarg_or_env(monkeypatch):
    """Built-in 'decorator' template is used by default."""
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    kv = Kyvvu(api_key="k")
    assert kv._template.name == "decorator"


def test_env_var_missing_file_raises(monkeypatch):
    """KV_TEMPLATE_LOCATION pointing at a missing file raises KyvvuConfigError."""
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", "/nonexistent/file.yaml")
    with pytest.raises(KyvvuConfigError, match="non-existent file"):
        Kyvvu(api_key="k")


def test_kwarg_overrides_env_var(tmp_path, monkeypatch):
    """Template kwarg wins over KV_TEMPLATE_LOCATION env var."""
    env_file = tmp_path / "env.yaml"
    env_file.write_text(covering_yaml("env"))
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(env_file))

    kwarg_file = tmp_path / "kwarg.yaml"
    kwarg_file.write_text(covering_yaml("kwarg"))
    custom = BehaviorTemplate.from_path(kwarg_file)

    kv = Kyvvu(api_key="k", template=custom)
    assert kv._template.name == "kwarg"
