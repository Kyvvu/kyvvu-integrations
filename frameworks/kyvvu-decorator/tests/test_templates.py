"""Tests for the kyvvu decorator integration template system.

Covers:
- condition_evaluator: exact match, name_pattern, dot-path
- helpers: interpolate / interpolate_dict with simple and default expressions
- BehaviorTemplate.match: first-match-wins, no-match returns None
- BehaviorTemplate: load (decorator integration), load_template
- langchain template: event → behavior mapping
- decorator template: kind/verb → behavior mapping
"""

from __future__ import annotations

import tempfile

import pytest

from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate, load_template
from kyvvu_templates.condition_evaluator import evaluate
from kyvvu_templates.helpers import interpolate, interpolate_dict


# ===========================================================================
# condition_evaluator
# ===========================================================================


class TestConditionEvaluator:
    def test_exact_match_passes(self):
        assert evaluate({"event": "on_llm_start"}, {"event": "on_llm_start"})

    def test_exact_match_fails(self):
        assert not evaluate({"event": "on_llm_end"}, {"event": "on_llm_start"})

    def test_empty_conditions_always_pass(self):
        assert evaluate({"event": "anything"}, {})

    def test_multiple_conditions_all_must_pass(self):
        ctx = {"event": "on_tool_start", "verb": "GET"}
        assert evaluate(ctx, {"event": "on_tool_start", "verb": "GET"})
        assert not evaluate(ctx, {"event": "on_tool_start", "verb": "POST"})

    def test_name_pattern_passes(self):
        assert evaluate({"name": "search_web"}, {"name_pattern": "^search.*"})

    def test_name_pattern_fails(self):
        assert not evaluate({"name": "write_file"}, {"name_pattern": "^search.*"})

    def test_name_pattern_case_insensitive(self):
        assert evaluate({"name": "SearchWeb"}, {"name_pattern": "^search.*"})

    def test_name_pattern_with_missing_name(self):
        assert not evaluate({}, {"name_pattern": "^search.*"})

    def test_missing_name_never_matches_even_catch_all_pattern(self):
        assert not evaluate({}, {"name_pattern": ".*"})
        assert not evaluate({"kind": "step.resource"}, {"name_pattern": ".*"})
        assert not evaluate({"name": None}, {"name_pattern": ".*"})

    def test_name_pattern_on_decorator_context(self):
        ctx = {"kind": "step.resource", "name": "read_crm", "verb": "GET"}
        assert evaluate(ctx, {"name_pattern": "^read_crm$"})
        assert not evaluate(ctx, {"name_pattern": "^write_"})

    def test_step_name_is_not_a_match_key(self):
        ctx = {"kind": "step.resource", "name": "read_crm"}
        assert not evaluate(ctx, {"step_name": "read_crm"})

    def test_function_name_pattern_is_plain_equality_now(self):
        # Removed from the evaluator; the loader rejects it (see the engine's
        # test_template_schema), so it can never be a pattern here.
        assert not evaluate({"name": "fetch_x"}, {"function_name_pattern": "^fetch"})

    def test_dot_path_exact_match(self):
        ctx = {"serialized": {"name": "gpt-4o"}}
        assert evaluate(ctx, {"serialized.name": "gpt-4o"})
        assert not evaluate(ctx, {"serialized.name": "claude-3"})

    def test_dot_path_missing_returns_none_fails(self):
        assert not evaluate({}, {"serialized.name": "gpt-4o"})

    def test_invalid_regex_does_not_raise(self):
        # Invalid pattern → treated as no-match
        assert not evaluate({"name": "foo"}, {"name_pattern": "[invalid"})


# ===========================================================================
# helpers — interpolate
# ===========================================================================


class TestInterpolate:
    def test_simple_placeholder_replaced(self):
        assert interpolate("Hello {{ name }}", {"name": "Alice"}) == "Hello Alice"

    def test_simple_placeholder_missing_becomes_empty(self):
        assert interpolate("Hello {{ name }}", {}) == "Hello "

    def test_default_used_when_missing(self):
        result = interpolate("{{ name | default('unknown') }}", {})
        assert result == "unknown"

    def test_default_not_used_when_present(self):
        result = interpolate("{{ name | default('unknown') }}", {"name": "Bob"})
        assert result == "Bob"

    def test_dot_path_simple(self):
        ctx = {"serialized": {"name": "gpt-4o"}}
        assert interpolate("{{ serialized.name }}", ctx) == "gpt-4o"

    def test_dot_path_with_default(self):
        ctx = {"serialized": {}}
        assert interpolate("{{ serialized.name | default('unknown') }}", ctx) == "unknown"

    def test_none_value_uses_default(self):
        result = interpolate("{{ x | default('fallback') }}", {"x": None})
        assert result == "fallback"

    def test_multiple_placeholders(self):
        result = interpolate("{{ a }} and {{ b }}", {"a": "foo", "b": "bar"})
        assert result == "foo and bar"

    def test_no_placeholder_passthrough(self):
        assert interpolate("plain string", {"a": "b"}) == "plain string"

    def test_double_quoted_default(self):
        result = interpolate('{{ x | default("fallback") }}', {})
        assert result == "fallback"


class TestInterpolateDict:
    def test_omit_empty_expression_resolving_to_nothing_is_omitted(self):
        """`| omit_empty` drops the key when nothing resolves; default('') and bare keep it."""
        d = {
            "a": "{{ kwargs.url | omit_empty }}",
            "b": "{{ kwargs.url | default('') }}",
            "c": "{{ kwargs.url }}",
        }
        result = interpolate_dict(d, {"kwargs": {}})
        assert "a" not in result
        assert result["b"] == ""
        assert result["c"] == ""
        assert interpolate_dict(d, {"kwargs": {"url": "h"}})["a"] == "h"

    def test_string_values_interpolated(self):
        d = {"step_name": "{{ function_name }}"}
        result = interpolate_dict(d, {"function_name": "fetch_data"})
        assert result["step_name"] == "fetch_data"

    def test_nested_dict_interpolated(self):
        d = {"properties": {"target": {"host": "{{ kwargs.url | default('') }}"}}}
        result = interpolate_dict(d, {"kwargs": {"url": "https://api.example.com"}})
        assert result["properties"]["target"]["host"] == "https://api.example.com"

    def test_non_string_values_pass_through(self):
        d = {"count": 42, "enabled": True}
        result = interpolate_dict(d, {})
        assert result["count"] == 42
        assert result["enabled"] is True

    def test_original_dict_not_mutated(self):
        d = {"step_name": "{{ function_name }}"}
        _ = interpolate_dict(d, {"function_name": "foo"})
        assert d["step_name"] == "{{ function_name }}"


# ===========================================================================
# Template matching through the public entry point, which owns the event budget.
# ===========================================================================


class TestTemplateMatching:
    def _rules(self):
        return [
            {
                "id": "model",
                "match": {"event": "on_llm_start"},
                "behavior": {"kind": "step.model"},
            },
            {
                "id": "tool",
                "match": {"event": "on_tool_start"},
                "behavior": {"kind": "step.resource", "verb": "GET"},
            },
        ]

    def test_first_match_returned(self):
        result = BehaviorTemplate({"rules": self._rules()}).match({"event": "on_llm_start"})
        assert result == {"kind": "step.model"}

    def test_second_rule_matched(self):
        result = BehaviorTemplate({"rules": self._rules()}).match({"event": "on_tool_start"})
        assert result == {"kind": "step.resource", "verb": "GET"}

    def test_no_match_returns_none(self):
        result = BehaviorTemplate({"rules": self._rules()}).match({"event": "unknown_event"})
        assert result is None

    def test_first_match_wins(self):
        rules = [
            {"id": "first", "match": {"event": "on_tool_start"}, "behavior": {"kind": "step.model"}},
            {"id": "second", "match": {"event": "on_tool_start"}, "behavior": {"kind": "step.resource"}},
        ]
        result = BehaviorTemplate({"rules": rules}).match({"event": "on_tool_start"})
        assert result["kind"] == "step.model"

    def test_behavior_interpolated(self):
        rules = [
            {
                "id": "model",
                "match": {"event": "on_llm_start"},
                "behavior": {"step_name": "{{ name | default('llm') }}"},
            }
        ]
        result = BehaviorTemplate({"rules": rules}).match({"event": "on_llm_start", "name": "ChatOpenAI"})
        assert result["step_name"] == "ChatOpenAI"

    def test_empty_match_block_matches_always(self):
        rules = [{"id": "fallback", "match": {}, "behavior": {"kind": "step.unknown"}}]
        result = BehaviorTemplate({"rules": rules}).match({"anything": "goes"})
        assert result["kind"] == "step.unknown"


# ===========================================================================
# BehaviorTemplate — load (decorator integration) / load_template
# ===========================================================================


class TestBehaviorTemplate:
    def test_load_langchain(self):
        t = load("langchain")
        assert isinstance(t, BehaviorTemplate)
        assert t.name == "langchain"
        assert len(t.rules) > 0

    def test_load_decorator(self):
        t = load("decorator")
        assert isinstance(t, BehaviorTemplate)
        assert t.name == "decorator"
        assert len(t.rules) > 0

    def test_load_unknown_raises(self):
        with pytest.raises(FileNotFoundError):
            load("no_such_template")

    def test_load_template_from_path(self):
        yaml_content = (
            "name: test\nversion: '1.0'\nrules:\n"
            "  - id: r1\n    match:\n      event: foo\n    behavior:\n      kind: step.model\n"
        )
        with tempfile.NamedTemporaryFile(suffix=".yaml", mode="w", delete=False) as f:
            f.write(yaml_content)
            path = f.name
        t = load_template(path)
        assert t.name == "test"
        result = t.match({"event": "foo"})
        assert result["kind"] == "step.model"

    def test_load_template_missing_path_raises(self):
        with pytest.raises(FileNotFoundError):
            load_template("/nonexistent/path/template.yaml")

    def test_repr(self):
        t = load("langchain")
        r = repr(t)
        assert "langchain" in r
        assert "rules=" in r

    def test_rules_property_is_snapshot(self):
        t = load("langchain")
        rules = t.rules
        original_len = len(rules)
        rules.clear()
        assert len(t.rules) == original_len  # original not mutated


# ===========================================================================
# LangChain template — event → behavior
# ===========================================================================


class TestLangChainTemplate:
    @pytest.fixture(scope="class")
    def template(self):
        return load("langchain")

    # Task lifecycle
    def test_chain_start_maps_to_task_start(self, template):
        result = template.match({"event": "on_chain_start", "name": "MyChain"})
        assert result["kind"] == "task.start"
        # the adapter contract P2.6: the match result classifies the behavior with kind
        # alone. Behavior forbids extra keys, so neither of these may appear.
        assert "scope" not in result
        assert "granularity" not in result
        assert result["step_name"] == "MyChain"

    def test_chain_end_maps_to_task_end(self, template):
        result = template.match({"event": "on_chain_end"})
        assert result["kind"] == "task.end"

    def test_chain_error_maps_to_task_error(self, template):
        result = template.match({"event": "on_chain_error"})
        assert result["kind"] == "task.error"

    def test_agent_finish_does_not_close_task(self, template):
        result = template.match({"event": "on_agent_finish"})
        assert result is None

    # LLM / model
    def test_llm_start_maps_to_step_model(self, template):
        result = template.match({
            "event": "on_llm_start",
            "name": "gpt-4o",
            "serialized": {"name": "ChatOpenAI"},
        })
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["step_name"] == "gpt-4o"
        assert result["properties"]["model"] == "gpt-4o"

    def test_chat_model_start_maps_to_step_model(self, template):
        result = template.match({
            "event": "on_chat_model_start",
            "name": "claude-3-5-sonnet",
            "serialized": {"name": "ChatAnthropic"},
        })
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["properties"]["model"] == "claude-3-5-sonnet"

    def test_llm_start_model_name_defaults(self, template):
        result = template.match({"event": "on_llm_start"})
        assert result["properties"]["model"] == "unknown"
        assert result["step_name"] == "llm"

    # Retrieval
    def test_retriever_start_maps_to_resource_get(self, template):
        result = template.match({"event": "on_retriever_start", "name": "PineconeRetriever"})
        assert result["kind"] == "step.resource"
        assert result["verb"] == "GET"
        assert result["properties"]["target"]["resource_type"] == "retriever"

    # Tool names do not determine read access.
    def test_search_tool_maps_to_resource_post_without_declaration(self, template):
        result = template.match({"event": "on_tool_start", "name": "search_web"})
        assert result["kind"] == "step.resource"
        assert result["verb"] == "POST"

    def test_fetch_tool_maps_to_resource_post_without_declaration(self, template):
        result = template.match({"event": "on_tool_start", "name": "fetch_page"})
        assert result["verb"] == "POST"

    def test_get_tool_maps_to_resource_post_without_declaration(self, template):
        result = template.match({"event": "on_tool_start", "name": "get_weather"})
        assert result["verb"] == "POST"

    def test_list_tool_maps_to_resource_post_without_declaration(self, template):
        result = template.match({"event": "on_tool_start", "name": "list_files"})
        assert result["verb"] == "POST"

    # Tool — write pattern
    def test_write_tool_maps_to_resource_post(self, template):
        result = template.match({"event": "on_tool_start", "name": "write_file"})
        assert result["kind"] == "step.resource"
        assert result["verb"] == "POST"

    def test_send_tool_maps_to_resource_post(self, template):
        result = template.match({"event": "on_tool_start", "name": "send_email"})
        assert result["verb"] == "POST"

    def test_create_tool_maps_to_resource_post(self, template):
        result = template.match({"event": "on_tool_start", "name": "create_record"})
        assert result["verb"] == "POST"

    def test_delete_tool_maps_to_resource_post(self, template):
        result = template.match({"event": "on_tool_start", "name": "delete_record"})
        assert result["verb"] == "POST"

    # Tool — default fallback
    def test_unknown_tool_defaults_to_resource_post(self, template):
        result = template.match({"event": "on_tool_start", "name": "my_custom_tool"})
        assert result["kind"] == "step.resource"
        assert result["verb"] == "POST"

    def test_tool_default_name_fallback(self, template):
        result = template.match({"event": "on_tool_start"})
        assert result["step_name"] == "tool"

    # Human approval — removed (dead code: no on_human_approval callback
    # in KyvvuLangChainHandler). Reserved for future use.
    def test_human_approval_no_longer_matches(self, template):
        result = template.match({"event": "on_human_approval", "result": "pass"})
        assert result is None

    # No match
    def test_unknown_event_returns_none(self, template):
        result = template.match({"event": "on_some_unknown_event"})
        assert result is None


# ===========================================================================
# Decorator template — kind/verb → behavior
# ===========================================================================


class TestDecoratorTemplate:
    @pytest.fixture(scope="class")
    def template(self):
        return load("decorator")

    # Model
    def test_model_call(self, template):
        result = template.match({
            "kind": "step.model",
            "name": "call_llm",
            "kwargs": {"model": "gpt-4o", "provider": "openai", "temperature": "0.7"},
        })
        assert result["kind"] == "step.model"
        assert result.get("verb") is None
        assert result["step_name"] == "call_llm"
        assert result["properties"]["model"] == "gpt-4o"
        assert result["properties"]["provider"] == "openai"
        assert result["properties"]["model_params"]["temperature"] == "0.7"

    def test_model_call_defaults(self, template):
        result = template.match({"kind": "step.model", "name": "f"})
        assert result["properties"]["model"] == "unknown"
        assert "provider" not in result["properties"]

    # Resource
    def test_resource_get(self, template):
        result = template.match({
            "kind": "step.resource",
            "verb": "GET",
            "name": "fetch_customer",
            "kwargs": {"url": "https://api.example.com", "resource_type": "customer"},
        })
        assert result["kind"] == "step.resource"
        assert result["verb"] == "GET"
        assert result["step_name"] == "fetch_customer"
        assert result["properties"]["target"]["host"] == "https://api.example.com"
        assert result["properties"]["target"]["resource_type"] == "customer"

    def test_resource_get_without_url_omits_host(self, template):
        """No url argument: the host key is absent, not an empty string."""
        result = template.match({
            "kind": "step.resource",
            "verb": "GET",
            "name": "read_faq",
            "kwargs": {"q": "hours"},
        })
        target = result["properties"]["target"]
        assert "host" not in target
        assert target["resource_type"] == "unknown"

    @pytest.mark.parametrize("verb", ["GET", "POST", "PATCH", "DELETE"])
    def test_every_resource_verb_omits_host_without_url(self, template, verb):
        result = template.match({
            "kind": "step.resource", "verb": verb, "name": "f", "kwargs": {},
        })
        assert "host" not in result["properties"]["target"]

    def test_resource_post(self, template):
        result = template.match({
            "kind": "step.resource", "verb": "POST",
            "name": "create_order",
            "kwargs": {"url": "https://api.example.com"},
        })
        assert result["verb"] == "POST"

    def test_resource_unknown_verb_has_no_match(self, template):
        result = template.match({
            "kind": "step.resource", "verb": "PUT",
            "name": "replace_record",
        })
        assert result is None

    def test_resource_patch(self, template):
        result = template.match({
            "kind": "step.resource", "verb": "PATCH",
            "name": "patch_record",
        })
        assert result["verb"] == "PATCH"

    def test_resource_delete(self, template):
        result = template.match({
            "kind": "step.resource", "verb": "DELETE",
            "name": "remove_record",
        })
        assert result["verb"] == "DELETE"

    # Messaging
    def test_message_send(self, template):
        result = template.match({
            "kind": "step.message", "verb": "POST",
            "name": "send_email",
            "kwargs": {"channel": "email", "recipient": "user@example.com"},
        })
        assert result["kind"] == "step.message"
        assert result["verb"] == "POST"
        assert result["properties"]["message"]["channel"] == "email"
        assert result["properties"]["message"]["recipient"] == "user@example.com"

    def test_message_read(self, template):
        result = template.match({
            "kind": "step.message", "verb": "GET",
            "name": "read_inbox",
            "kwargs": {"channel": "slack"},
        })
        assert result["verb"] == "GET"
        assert result["properties"]["message"]["channel"] == "slack"

    # Credentials
    def test_credential_read(self, template):
        result = template.match({
            "kind": "step.credential", "verb": "GET",
            "name": "get_api_key",
            "kwargs": {"name": "openai_key", "provider": "aws_secrets"},
        })
        assert result["kind"] == "step.credential"
        assert result["properties"]["auth"]["credential_name"] == "openai_key"
        assert result["properties"]["auth"]["provider"] == "aws_secrets"

    # Gate
    def test_gate_check(self, template):
        result = template.match({
            "kind": "step.gate",
            "name": "request_approval",
            "kwargs": {"check_type": "pii", "result": "pass"},
        })
        assert result["kind"] == "step.gate"
        assert result["properties"]["kind"] == "human"
        assert "guard" not in result["properties"]
        # The template carries no decision: the decorator records it.
        assert "output" not in result

    def test_gate_defaults(self, template):
        result = template.match({"kind": "step.gate", "name": "approve"})
        assert result["properties"]["kind"] == "human"
        assert "guard" not in result["properties"]

    # Self-inspection
    def test_self_get(self, template):
        result = template.match({"kind": "step.self", "verb": "GET", "name": "read_memory"})
        assert result["kind"] == "step.self"
        assert result["verb"] == "GET"

    def test_self_post(self, template):
        result = template.match({"kind": "step.self", "verb": "POST", "name": "update_memory"})
        assert result["verb"] == "POST"

    # Exec
    def test_exec_run(self, template):
        result = template.match({"kind": "step.exec", "name": "run_script"})
        assert result["kind"] == "step.exec"
        assert result["step_name"] == "run_script"

    # Unknown
    def test_unknown_step(self, template):
        result = template.match({"kind": "step.unknown", "name": "mystery_fn"})
        assert result["kind"] == "step.unknown"
        assert result["step_name"] == "mystery_fn"

    # No match
    def test_unrecognized_step_type_returns_none(self, template):
        result = template.match({"kind": "step.nonexistent", "name": "f"})
        assert result is None
