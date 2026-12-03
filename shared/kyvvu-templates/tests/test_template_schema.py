# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The template loader fails at load on a malformed rule (#572)."""
from __future__ import annotations

import logging
from typing import Any

import pytest
from kyvvu_engine import KyvvuConfigError

from kyvvu_templates import BehaviorTemplate, TemplateError, schema


def _rule(**over: Any) -> dict[str, Any]:
    rule: dict[str, Any] = {
        "id": "r1",
        "match": {"event": "e"},
        "behavior": {"kind": "step.model"},
    }
    rule.update(over)
    return rule


def _load(*rules: Any) -> BehaviorTemplate:
    return BehaviorTemplate({"name": "t", "context_keys": ["event", "kwargs", "serialized"], "rules": list(rules)})


def test_a_well_formed_template_loads_and_matches() -> None:
    tpl = _load(_rule(), _rule(id="fallback", match={}, behavior={"kind": "step.unknown"}))
    assert tpl.match({"event": "e"}) == {"kind": "step.model"}
    assert tpl.match({"event": "other"}) == {"kind": "step.unknown"}


def test_error_is_config_error_and_value_error() -> None:
    with pytest.raises(TemplateError) as exc:
        _load("x")
    assert isinstance(exc.value, KyvvuConfigError)
    assert isinstance(exc.value, ValueError)


@pytest.mark.parametrize("bad", [None, "x", 3, ["a"]])
def test_rule_not_a_mapping(bad: Any) -> None:
    with pytest.raises(TemplateError, match="rule #1.*must be a mapping"):
        _load(bad)


@pytest.mark.parametrize("key,hint", [("conditions", "match"), ("output", "behavior")])
def test_legacy_keys_get_a_hint(key: str, hint: str) -> None:
    rule = _rule()
    rule[key] = {}
    with pytest.raises(TemplateError, match=f"'{key}' is not a rule key; rename '{key}' -> '{hint}'"):
        _load(rule)


def test_the_documented_legacy_example_is_rejected() -> None:
    legacy = {
        "name": "x",
        "rules": [
            {"name": "llm_call", "conditions": {"kind": "step.model"},
             "output": {"properties": {}}},
        ],
    }
    with pytest.raises(TemplateError, match="rename 'name' -> 'id', 'conditions' -> 'match', 'output' -> 'behavior'"):
        BehaviorTemplate(legacy)


def test_unknown_rule_key() -> None:
    with pytest.raises(TemplateError, match="unknown rule key 'extra'.*id"):
        _load(_rule(extra="x"))


def test_missing_behavior_and_missing_match() -> None:
    no_behavior = _rule()
    del no_behavior["behavior"]
    with pytest.raises(TemplateError, match="rule 'r1'.*missing required key 'behavior'"):
        _load(no_behavior)
    no_match = _rule()
    del no_match["match"]
    with pytest.raises(TemplateError, match="explicit 'match: {}'"):
        _load(no_match)


def test_non_mapping_match_and_behavior() -> None:
    with pytest.raises(TemplateError, match="'match' must be a mapping"):
        _load(_rule(match="a"))
    with pytest.raises(TemplateError, match="'behavior' must be a mapping"):
        _load(_rule(behavior="a"))
    with pytest.raises(TemplateError, match="'properties' must be a mapping"):
        _load(_rule(behavior={"properties": "a"}))


def test_missing_and_duplicate_id() -> None:
    no_id = _rule()
    del no_id["id"]
    with pytest.raises(TemplateError, match="missing 'id'"):
        _load(no_id)
    with pytest.raises(TemplateError, match="duplicate id 'r1'.*#1.*#2"):
        _load(_rule(), _rule())
    with pytest.raises(TemplateError, match="missing 'id'"):
        _load(_rule(id=""))


def test_function_name_pattern_was_removed() -> None:
    with pytest.raises(
        TemplateError,
        match="`function_name_pattern` was removed; use `name_pattern`",
    ):
        _load(_rule(match={"function_name_pattern": "^a"}))


@pytest.mark.parametrize("key", ["name_pattern"])
def test_invalid_regex(key: str) -> None:
    with pytest.raises(TemplateError, match=f"'{key}' is not a valid regex"):
        _load(_rule(match={key: "("}))
    with pytest.raises(TemplateError, match="must be a regex string"):
        _load(_rule(match={key: 5}))


def test_unknown_behavior_key() -> None:
    with pytest.raises(TemplateError, match="unknown behavior key 'step_typ'.*kind"):
        _load(_rule(behavior={"step_typ": "step.model"}))


@pytest.mark.parametrize("field", ["kind", "verb"])
def test_values_outside_the_enums(field: str) -> None:
    with pytest.raises(TemplateError, match=f"behavior {field} 'BOGUS'"):
        _load(_rule(behavior={field: "BOGUS"}))


def test_interpolated_values_are_not_checked_at_load() -> None:
    tpl = _load(_rule(behavior={"verb": "{{ verb | default('POST') }}", "kind": "step.resource"}))
    assert tpl.match({"event": "e"}) == {"verb": "POST", "kind": "step.resource"}


def test_unknown_match_key_warns_once_and_loads(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu.templates"):
        _load(
            _rule(id="a", match={"evnt": "x"}),
            _rule(id="b", match={"evnt": "y", "kwargs.path": "p", "event": "e"}),
        )
    warned = [r.getMessage() for r in caplog.records]
    assert len(warned) == 1
    assert "'evnt'" in warned[0] and "rule 'a'" in warned[0]


def test_a_misspelled_acs_context_key_still_warns(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu.templates"):
        _load(_rule(id="a", match={"has_path_argumnt": True}))
    warned = [r.getMessage() for r in caplog.records]
    assert len(warned) == 1 and "'has_path_argumnt'" in warned[0]


def test_known_match_keys_and_dot_paths_do_not_warn(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu.templates"):
        _load(_rule(match={"event": "e", "serialized.name": "n", "name_pattern": "^a"}))
    assert not caplog.records


def test_a_removed_match_key_is_an_error_with_its_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(schema.REMOVED_MATCH_KEYS, "old_key", "use 'new_key' instead")
    with pytest.raises(TemplateError, match="match key 'old_key': use 'new_key' instead"):
        _load(_rule(match={"old_key": 1}))


def test_context_keys_are_local_to_each_template(caplog: pytest.LogCaptureFixture) -> None:
    data = {"name": "custom", "context_keys": ["private", "event"],
            "rules": [_rule(match={"private.path": "x", "name_pattern": "^a"})]}
    template = BehaviorTemplate(data)
    assert template.context_keys == frozenset({"private", "event"})
    assert template.match({"private": {"path": "x"}, "name": "abc"}) == {"kind": "step.model"}
    assert not caplog.records
    BehaviorTemplate({**data, "context_keys": ["event"]})
    assert "private.path" in caplog.text
    assert "not declared" in caplog.text


@pytest.mark.parametrize("declaration", ["event", [1], [""], ["nested.path"], None])
def test_invalid_context_declaration_is_rejected(declaration: Any) -> None:
    with pytest.raises(TemplateError, match="context_keys"):
        BehaviorTemplate({"context_keys": declaration, "rules": [_rule()]})


def test_overlay_inherits_and_extends_context_declaration(caplog: pytest.LogCaptureFixture) -> None:
    base = BehaviorTemplate({"context_keys": ["event"], "rules": [_rule()]})
    overlay = base.overlay({"context_keys": ["custom"], "rules": [_rule(match={"custom": True})]}, extend=True)
    assert overlay.context_keys == frozenset({"event", "custom"})
    assert overlay.match({"custom": True}) == {"kind": "step.model"}
    assert not caplog.records


@pytest.mark.parametrize("declaration", ["event", [1], [""], ["nested.path"], None, [{}]])
def test_overlay_rejects_invalid_context_declaration(declaration: Any) -> None:
    base = BehaviorTemplate({"context_keys": ["event"], "rules": [_rule()]})
    with pytest.raises(TemplateError, match="context_keys"):
        base.overlay({"context_keys": declaration, "rules": []})


def test_legacy_template_without_declaration_still_matches(caplog: pytest.LogCaptureFixture) -> None:
    template = BehaviorTemplate({"rules": [_rule(match={"private_field": 1})]})
    assert template.match({"private_field": 1}) == {"kind": "step.model"}
    assert len(caplog.records) == 1
    assert "not declared" in caplog.text
