"""Tests for BehaviorTemplate class — factory methods, match, validation."""
from __future__ import annotations

import pytest

from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate


class TestFromBuiltin:

    def test_load_decorator(self):
        t = load("decorator")
        assert isinstance(t, BehaviorTemplate)
        assert t.name == "decorator"
        assert len(t.rules) > 0

    def test_load_langchain(self):
        t = load("langchain")
        assert isinstance(t, BehaviorTemplate)
        assert t.name == "langchain"
        assert len(t.rules) > 0

    def test_nonexistent_raises_file_not_found(self):
        with pytest.raises(FileNotFoundError):
            load("nonexistent")


class TestFromPath:

    def test_load_valid_file(self, tmp_path):
        yaml_file = tmp_path / "test.yaml"
        yaml_file.write_text(
            "name: test\nversion: '1.0'\nrules:\n"
            "  - id: r1\n    match:\n      event: foo\n    behavior:\n      kind: step.model\n"
        )
        t = BehaviorTemplate.from_path(yaml_file)
        assert t.name == "test"
        assert t.version == "1.0"

    def test_nonexistent_path_raises(self):
        with pytest.raises(FileNotFoundError):
            BehaviorTemplate.from_path("/nonexistent/path/template.yaml")

    def test_malformed_yaml_raises(self, tmp_path):
        yaml_file = tmp_path / "bad.yaml"
        yaml_file.write_text("- just a list\n- not a dict\n")
        with pytest.raises(ValueError, match="must be a"):
            BehaviorTemplate.from_path(yaml_file)

    def test_missing_rules_key_raises(self, tmp_path):
        yaml_file = tmp_path / "norules.yaml"
        yaml_file.write_text("name: test\nversion: '1.0'\n")
        with pytest.raises(ValueError, match="missing required 'rules' key"):
            BehaviorTemplate.from_path(yaml_file)


class TestMatch:

    def _make_template(self):
        return BehaviorTemplate({
            "name": "test",
            "version": "1.0",
            "rules": [
                {
                    "id": "specific", "match": {"event": "on_llm_start"},
                    "behavior": {"kind": "step.model"},
                },
                {"id": "fallback", "match": {}, "behavior": {"kind": "step.unknown"}},
            ],
        })

    def test_first_matching_rule_returned(self):
        t = self._make_template()
        result = t.match({"event": "on_llm_start"})
        assert result is not None
        assert result["kind"] == "step.model"

    def test_no_match_returns_none(self):
        t = BehaviorTemplate({
            "name": "test", "version": "1.0",
            "rules": [{"id": "r1", "match": {"event": "specific"}, "behavior": {"kind": "step.model"}}],
        })
        result = t.match({"event": "unknown"})
        assert result is None

    def test_rule_order_respected(self):
        """Named rule before generic fallback is returned first."""
        t = self._make_template()
        result = t.match({"event": "on_llm_start"})
        assert result["kind"] == "step.model"
        # Non-matching event falls through to fallback
        result2 = t.match({"event": "other"})
        assert result2 is not None
        assert result2["kind"] == "step.unknown"


class TestAttributes:

    def test_name_version_populated(self):
        t = BehaviorTemplate({"name": "foo", "version": "2.0", "rules": []})
        assert t.name == "foo"
        assert t.version == "2.0"

    def test_rules_is_defensive_copy(self):
        t = load("langchain")
        rules = t.rules
        original_len = len(rules)
        rules.clear()
        assert len(t.rules) == original_len

    def test_repr(self):
        t = load("langchain")
        r = repr(t)
        assert "langchain" in r
        assert "rules=" in r


class TestGoldenFiles:
    """Built-in templates load, validate, and have expected rule shapes."""

    def test_decorator_template_valid(self):
        t = load("decorator")
        assert t.name == "decorator"
        assert t.version
        for rule in t.rules:
            assert "behavior" in rule

    def test_langchain_template_valid(self):
        t = load("langchain")
        assert t.name == "langchain"
        assert t.version
        for rule in t.rules:
            assert "behavior" in rule
