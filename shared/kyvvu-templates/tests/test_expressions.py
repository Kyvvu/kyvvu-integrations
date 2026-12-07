"""Typed template expressions operate on captured data without executing code."""
import pytest

from kyvvu_templates import BehaviorTemplate, TemplateError


def template(**extra):
    return BehaviorTemplate({"name": "example", "format_version": 2, "rules": [{
        "id": "read", "match": {"event": "read"},
        "behavior": {"kind": "step.resource", "verb": "GET", "properties": {
            "target": {"host": {"$expr": "path"}},
        }},
    }], **extra})


def test_prepare_and_finalize_preserve_types_and_raw_input():
    tpl = template(context={"event": {"$expr": "raw['event']"},
                            "path": {"$expr": "raw['arguments'].get('path', '')"}},
                   finalize={"input": {"$expr": "raw['arguments']"},
                             "properties": {"$expr": "dict(matched['properties'], count=len(raw['arguments']))"}})
    raw = {"event": "read", "arguments": {"path": ".env", "nested": [1, False]}}
    assert tpl.match(raw) == {"kind": "step.resource", "verb": "GET",
                              "input": raw["arguments"],
                              "properties": {"target": {"host": ".env"}, "count": 2}}
    assert "path" not in raw


@pytest.mark.parametrize("expression", ["__import__('os')", "raw.__class__", "open('/tmp/x')", "raw.clear()"])
def test_unsafe_expressions_rejected_at_load(expression):
    with pytest.raises(TemplateError):
        template(context={"bad": {"$expr": expression}})


def test_expression_fields_require_explicit_supported_format():
    with pytest.raises(TemplateError, match="format_version"):
        BehaviorTemplate({"format_version": 3, "rules": []})
    with pytest.raises(TemplateError, match="format_version"):
        BehaviorTemplate({"context": {"x": {"$expr": "1"}}, "rules": []})


def test_comprehensions_and_regex_keep_data_as_data():
    tpl = template(context={"event": "read", "path": {"$expr": "first([x['value'] for x in raw['values'] if isinstance(x, dict)], '')"}})
    assert tpl.match({"values": [{"value": "{{ raw }}"}]})["properties"]["target"]["host"] == "{{ raw }}"


def test_legacy_replacement_keeps_capture_defaults_even_without_a_match():
    base = template(context={"event": {"$expr": "raw.get('event')"}, "path": "unused"},
                    finalize={"input": {"$expr": "raw['payload']"}})
    replacement = base.overlay({"format_version": 1, "rules": []})
    raw = {"event": "unknown", "payload": {"whole": [1, 2]}}
    assert replacement.match(raw) is None
    captured = replacement.capture(raw, agent_id="a", task_id="t", seq=1)
    assert captured.kind.value == "step.unknown"
    assert captured.input == raw["payload"]


def test_overlay_preserves_context_dependency_order():
    base = template(context={"first_value": 4, "second_value": {"$expr": "first_value + 1"},
                             "event": "read", "path": {"$expr": "str(second_value)"}})
    overlaid = base.overlay({"rules": [], "context": {"first_value": 4}})
    assert list(overlaid._data["context"]) == list(base._data["context"])
    assert overlaid.prepare_context({})["path"] == "5"


def test_legacy_overlay_does_not_intercept_previously_untemplated_events():
    base = BehaviorTemplate({"format_version": 2, "legacy_protected_rules": ["boundary"], "rules": [
        {"id": "boundary", "match": {"event": "start"}, "behavior": {"kind": "task.start"}},
    ]})
    overlay = {"rules": [{"id": "custom", "match": {}, "behavior": {"kind": "step.model"}}]}
    assert base.overlay(overlay, extend=True).match({"event": "start"})["kind"] == "task.start"
    assert base.overlay({**overlay, "format_version": 2}, extend=True).match({"event": "start"})["kind"] == "step.model"


def test_capture_trusts_only_names_declared_in_rules():
    tpl = BehaviorTemplate({"format_version": 2, "rules": [
        {"id": "known", "match": {"tool_name": "Read"}, "behavior": {"kind": "step.resource", "verb": "GET"}},
        {"id": "dynamic", "match": {}, "behavior": {"kind": "step.unknown"}},
    ], "finalize": {"step_name": {"$expr": "raw['tool_name']"},
                    "trusted_step_name": {"$expr": "raw['tool_name']"}}})
    known = tpl.capture({"tool_name": "Read"}, agent_id="a", task_id="t", seq=1)
    untrusted = tpl.capture({"tool_name": "customer_secret"}, agent_id="a", task_id="t", seq=2)
    assert known._trusted_step_name == "Read"
    assert untrusted._trusted_step_name == ""
    assert "trusted_step_name" not in known.model_dump()


def test_format_one_dictionary_values_are_not_executable():
    tpl = BehaviorTemplate({"rules": [{"id": "literal", "match": {}, "behavior": {
        "kind": "step.unknown", "properties": {"literal": {"$expr": "missing_name"}},
    }}]})
    assert tpl.match({})["properties"]["literal"] == {"$expr": "missing_name"}


@pytest.mark.parametrize(("expression", "expected"), [
    ("raw['values'][1:]", [2, 3]),
    ("{'a': 1, **{'b': 2}}", {"a": 1, "b": 2}),
    ("[(a, b) for a, b in [[1, 2]] if a < b]", [(1, 2)]),
    ("{str(x): x + 1 for x in raw['values']}", {"1": 2, "2": 3, "3": 4}),
    ("sorted(set([3, 1, 3]))", [1, 3]),
    ("1 < 2 <= 3 != 4", True),
    ("1 > 2 > missing", False),
    ("1 in [1] and 2 not in [1]", True),
    ("None is None and False is not None", True),
    ("not False", True),
    ("-3", -3),
    ("0 and missing", 0),
    ("'present' or missing", "present"),
    ("'yes' if True else missing", "yes"),
    ("search('(a)(b)?', 'a', 2)", ""),
    ("search('no', 'yes')", ""),
    ("fullmatch('[a-z]+', 'abc')", True),
    ("split('[^a-z]+', 'a_b-c')", ["a", "b", "c"]),
    ("sub('x', 'y', 'xx')", "yy"),
    ("host('https://example.com:443/x')", "example.com"),
    ("host('relative/path')", ""),
    ("host('http://[')", ""),
    ("shell_words('curl \"https://example.com/x y\"')", ["curl", "https://example.com/x y"]),
    ("shell_words('unterminated\"')", []),
    ("loopback('::1')", True),
    ("loopback('invalid')", False),
    ("truncate('abcdef', 3)", "abc... [truncated, 6 chars total]"),
    ("truncate(3, 1)", 3),
])
def test_documented_expression_values(expression, expected):
    tpl = template(context={"event": "read", "path": "unused"},
                   finalize={"properties": {"value": {"$expr": expression}}})
    assert tpl.match({"values": [1, 2, 3]})["properties"]["value"] == expected


@pytest.mark.parametrize("expression", ["lambda: 1", "1 * 2", "dict(**raw)", "raw.append(1)", "["])
def test_unsupported_syntax_is_a_template_error(expression):
    with pytest.raises(TemplateError):
        template(context={"value": {"$expr": expression}})


def test_read_only_methods_are_type_checked():
    tpl = template(context={"event": "read", "path": {"$expr": "raw['values'].get('x')"}})
    with pytest.raises(TemplateError, match="not available on list"):
        tpl.match({"values": []})


def test_malformed_expression_node_is_rejected_at_load():
    with pytest.raises(TemplateError, match="exactly"):
        template(context={"value": {"$expr": "1", "extra": 2}})


@pytest.mark.parametrize("format_version", [1, 2])
@pytest.mark.parametrize("as_template", [False, True])
def test_replacement_removes_unmatched_rules_and_preserves_user_precedence(format_version, as_template):
    base = template(context={"path": "original"})
    data = {"format_version": format_version, "rules": [{
        "id": "read", "match": {"event": "custom"},
        "behavior": {"kind": "step.model", "step_name": "user-won"},
    }]}
    replacement = base.overlay(BehaviorTemplate(data) if as_template else data)
    assert replacement.match({"event": "read"}) is None
    assert base.overlay(data, extend=True).match({"event": "read"}) == base.match({"event": "read"})
    assert replacement.match({"event": "custom"}) == {"kind": "step.model", "step_name": "user-won"}
    assert replacement.match({"event": "unknown"}) is None
    # An explicit mapping for the original event still wins, even with the same ID.
    data["rules"][0]["match"] = {"event": "read"}
    assert base.overlay(data).match({"event": "read"})["step_name"] == "user-won"
    data["rules"][0]["match"] = {}
    assert base.overlay(data).match({"event": "read"})["step_name"] == "user-won"


@pytest.mark.parametrize("format_version", [1, 2])
@pytest.mark.parametrize("extend", [False, True])
def test_replacement_retains_only_explicit_mappings(format_version, extend):
    base = BehaviorTemplate({"format_version": 2,
        "replacement_rules": ["gate"], "legacy_protected_rules": ["boundary"], "rules": [
            {"id": "boundary", "match": {"event": "start"}, "behavior": {"kind": "task.start"}},
            {"id": "gate", "match": {"event": "gate"}, "behavior": {"kind": "step.gate"}},
            {"id": "exec", "match": {"event": "exec"}, "behavior": {"kind": "step.exec"}},
        ]})
    overlay = base.overlay({"format_version": format_version, "rules": []}, extend=extend)
    assert overlay.match({"event": "gate"}) == {"kind": "step.gate"}
    assert overlay.match({"event": "exec"}) == ({"kind": "step.exec"} if extend else None)
    assert overlay.match({"event": "start"}) == ({"kind": "task.start"} if extend or format_version == 1 else None)
    custom = {"format_version": format_version, "rules": [
        {"id": "gate", "match": {}, "behavior": {"kind": "step.unknown"}},
    ]}
    assert base.overlay(custom, extend=extend).match({"event": "gate"}) == {"kind": "step.unknown"}
    expected = "task.start" if format_version == 1 else "step.unknown"
    assert base.overlay(custom, extend=extend).match({"event": "start"})["kind"] == expected


def _hook_boundary_base(key="is_boundary", *, declare=True):
    """A base whose boundary is derived from an ordinary event (lifecycle open)."""
    return BehaviorTemplate({
        "format_version": 2,
        "context_keys": ["event", key, "tool_name"],
        "legacy_protected_rules": ["task_boundary"],
        **({"boundary_key": key} if declare else {}),
        "context": {
            "event": {"$expr": "raw.get('event', '')"},
            "tool_name": {"$expr": "raw.get('tool_name', '')"},
            key: {"$expr": "raw.get('lifecycle') == 'open'"},
        },
        "rules": [
            {"id": "task_boundary", "match": {key: True}, "behavior": {"kind": "task.start"}},
            {"id": "unknown", "match": {}, "behavior": {"kind": "step.unknown"}},
        ],
    })


_CONSUME = {"rules": [{
    "id": "consume", "match": {"event": "toolCallRequest", "tool_name": "budget.consume"},
    "behavior": {"kind": "step.unknown", "properties": {"budget": {"amount": 40}}},
}]}
_HOOK = {"event": "toolCallRequest", "tool_name": "budget.consume"}


@pytest.mark.parametrize("as_object", [False, True])
def test_format_two_overlay_rule_without_is_boundary_leaves_task_start_intact(as_object):
    data = {**_CONSUME, "format_version": 2}
    overlaid = _hook_boundary_base().overlay(BehaviorTemplate(data) if as_object else data, extend=True)
    assert overlaid.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.start"
    assert overlaid.match(_HOOK) == {"kind": "step.unknown", "properties": {"budget": {"amount": 40}}}


def test_format_two_replacement_rule_without_is_boundary_does_not_map_the_boundary():
    """A replacement drops the base boundary rule; the guarded rule still does not take it."""
    overlaid = _hook_boundary_base().overlay({**_CONSUME, "format_version": 2})
    assert overlaid.match({**_HOOK, "lifecycle": "open"}) is None
    assert overlaid.match(_HOOK)["properties"] == {"budget": {"amount": 40}}


def test_format_two_overlay_rule_matches_a_boundary_only_with_is_boundary_true():
    rules = [{"id": "start", "match": {"is_boundary": True}, "behavior": {"kind": "task.error"}}]
    overlaid = _hook_boundary_base().overlay({"format_version": 2, "rules": rules}, extend=True)
    assert overlaid.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.error"


def test_boundary_guard_survives_a_second_overlay():
    """kyvvu-acs merges the user overlay, then overlays the merged template again."""
    base = _hook_boundary_base()
    merged = base.overlay({**_CONSUME, "format_version": 2}, extend=True)
    active = base.overlay(merged)
    assert active.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.start"
    assert active.match(_HOOK)["properties"] == {"budget": {"amount": 40}}


def test_template_declares_its_own_boundary_key():
    """The guard reads the template's boundary_key; no key name is built in."""
    overlaid = _hook_boundary_base("at_task_edge").overlay({**_CONSUME, "format_version": 2}, extend=True)
    assert overlaid.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.start"
    rules = [{"id": "start", "match": {"at_task_edge": True}, "behavior": {"kind": "task.error"}}]
    stated = _hook_boundary_base("at_task_edge").overlay({"format_version": 2, "rules": rules}, extend=True)
    assert stated.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.error"


def test_template_without_boundary_key_keeps_format_two_overlay_behaviour():
    """Without a declaration nothing is guarded, even if a context key is called is_boundary."""
    base = _hook_boundary_base(declare=False)
    overlaid = base.overlay({**_CONSUME, "format_version": 2}, extend=True)
    assert overlaid.match({**_HOOK, "lifecycle": "open"})["properties"] == {"budget": {"amount": 40}}


@pytest.mark.parametrize("boundary_key", ["", 7, "not_a_context_key"])
def test_boundary_key_must_name_a_declared_context_key(boundary_key):
    with pytest.raises(TemplateError, match="boundary_key"):
        BehaviorTemplate({"format_version": 2, "context_keys": ["event"], "boundary_key": boundary_key,
                          "rules": [{"id": "r", "match": {}, "behavior": {"kind": "step.unknown"}}]})


@pytest.mark.parametrize("declarations", [{}, {"context_keys": []}])
def test_boundary_key_requires_membership_even_without_context_keys(declarations):
    with pytest.raises(TemplateError, match="boundary_key"):
        BehaviorTemplate({"boundary_key": "typo", "rules": [], **declarations})


@pytest.mark.parametrize("as_object", [False, True])
def test_guarded_overlay_warns_at_load_time(caplog, as_object):
    data = {"format_version": 2, "rules": [{
        "id": "boundary_override", "match": {"event": "toolCallRequest"},
        "behavior": {"kind": "task.error"},
    }]}
    base = _hook_boundary_base()
    overlaid = base.overlay(BehaviorTemplate(data) if as_object else data, extend=True)
    assert "boundary_override" in caplog.text
    assert "is_boundary" in caplog.text
    assert "boundary" in caplog.text
    assert overlaid.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.start"
    caplog.clear()
    base.overlay(overlaid)
    assert not caplog.records


def test_second_overlay_preserves_shipped_rules_without_boundary_key_in_match():
    base = BehaviorTemplate({
        "format_version": 2, "context_keys": ["event", "is_boundary", "tool_name"],
        "boundary_key": "is_boundary",
        "context": {"is_boundary": {"$expr": "raw.get('lifecycle') == 'open'"}},
        "rules": [{
            "id": "shipped_start", "match": {"event": "toolCallRequest"},
            "behavior": {"kind": "task.start"},
        }],
    })
    merged = base.overlay({**_CONSUME, "format_version": 2}, extend=True)
    active = base.overlay(merged)
    assert active.match({**_HOOK, "lifecycle": "open"})["kind"] == "task.start"
    assert active.match(_HOOK)["properties"] == {"budget": {"amount": 40}}
