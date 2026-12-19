"""Edge case tests for behavioral templates.

Covers:
- Nested chain events (LangChain template)
- Streaming tokens (LangChain template)
- Error mapping (LangChain template)
- Missing/null context keys (decorator template)
- Decorator-supported step types matchable
- First-match-wins semantics (general)
- Unknown event fallback (general)
"""

from __future__ import annotations

import pytest

from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate


# ===========================================================================
# LangChain template edge cases
# ===========================================================================


class TestLangChainEdgeCases:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return load("langchain")

    def test_nested_chain_inner_ignored(self, template: BehaviorTemplate) -> None:
        """Two on_chain_start events both match the same rule (task.start).

        The langchain template has a single on_chain_start rule that maps to
        task.start. The integration layer (KyvvuLangChainHandler) is responsible
        for distinguishing top-level vs inner chains. The template itself matches
        both identically -- verify that behavior is consistent.
        """
        top_level = template.match({"event": "on_chain_start", "name": "OuterChain"})
        inner = template.match({"event": "on_chain_start", "name": "InnerChain"})

        assert top_level is not None
        assert inner is not None
        assert top_level["kind"] == "task.start"
        assert inner["kind"] == "task.start"
        assert top_level["step_name"] == "OuterChain"
        assert inner["step_name"] == "InnerChain"

    def test_streaming_tokens_no_separate_behavior(self, template: BehaviorTemplate) -> None:
        """on_llm_new_token has no rule in the langchain template.

        Streaming tokens are not mapped to a separate behavior -- they return
        None (no match). The decorator integration aggregates tokens internally and only emits
        a single step.model behavior for the full LLM call.
        """
        result = template.match({"event": "on_llm_new_token", "token": "Hello"})
        assert result is None

    def test_tool_error_mapping(self, template: BehaviorTemplate) -> None:
        """on_tool_error has no dedicated rule in the langchain template.

        Tool errors are not separately mapped -- they return None. The
        integration layer handles tool errors via on_chain_error or by
        recording the error on the parent step.
        """
        result = template.match(
            {
                "event": "on_tool_error",
                "name": "search_web",
                "error": "ConnectionError",
            }
        )
        assert result is None

    def test_chain_error_mapping(self, template: BehaviorTemplate) -> None:
        """on_chain_error maps to task.error."""
        result = template.match(
            {
                "event": "on_chain_error",
                "name": "MyChain",
                "error": "ValueError: bad input",
            }
        )
        assert result is not None
        assert result["kind"] == "task.error"
        # the adapter contract P2.6: the match result classifies the behavior with kind
        # alone. Behavior forbids extra keys, so neither of these may appear.
        assert "scope" not in result
        assert "granularity" not in result
        assert result["step_name"] == "MyChain"


# ===========================================================================
# Decorator template edge cases
# ===========================================================================


class TestDecoratorEdgeCases:
    @pytest.fixture(scope="class")
    def template(self) -> BehaviorTemplate:
        return load("decorator")

    def test_missing_context_keys_falls_through(self, template: BehaviorTemplate) -> None:
        """Empty context matches no rule -- returns None (no catch-all for
        arbitrary contexts; the decorator template's fallback requires
        kind='step.unknown').
        """
        result = template.match({})
        assert result is None

    def test_minimal_context_no_crash(self, template: BehaviorTemplate) -> None:
        """Context with only kind still matches the corresponding rule."""
        result = template.match({"kind": "step.model"})
        assert result is not None
        assert result["kind"] == "step.model"

    def test_null_values_in_context(self, template: BehaviorTemplate) -> None:
        """Context with None values -- Jinja2 default() handles gracefully."""
        result = template.match(
            {
                "kind": "step.model",
                "name": None,
                "kwargs": None,
            }
        )
        assert result is not None
        assert result["kind"] == "step.model"
        # name is None -> interpolation produces empty string
        assert result["step_name"] == ""
        # kwargs is None -> nested dot-path produces default
        assert result["properties"]["model"] == "unknown"

    def test_all_step_types_matchable(self, template: BehaviorTemplate) -> None:
        """Each decorator-supported step type has a matching rule.

        Create a context for each and verify the output kind.
        """
        step_type_contexts = {
            "task.start": {"kind": "task.start", "name": "start"},
            "task.end": {"kind": "task.end", "name": "end"},
            "task.error": {"kind": "task.error", "name": "error"},
            # Idle boundaries are emitted by task cleanup, outside the decorator.
            "step.model": {"kind": "step.model", "name": "llm"},
            "step.resource": {
                "kind": "step.resource",
                "verb": "GET",
                "name": "fetch",
            },
            "step.message": {
                "kind": "step.message",
                "verb": "POST",
                "name": "send",
            },
            "step.credential": {
                "kind": "step.credential",
                "verb": "GET",
                "name": "get_key",
            },
            "step.gate": {"kind": "step.gate", "name": "approve"},
            "step.self": {
                "kind": "step.self",
                "verb": "GET",
                "name": "read_mem",
            },
            "step.exec": {"kind": "step.exec", "name": "run"},
            "step.unknown": {
                "kind": "step.unknown",
                "name": "mystery",
            },
        }

        for expected_type, ctx in step_type_contexts.items():
            result = template.match(ctx)
            assert result is not None, f"No match for {expected_type}"
            assert result["kind"] == expected_type, f"Expected {expected_type}, got {result['kind']}"


# ===========================================================================
# General template engine edge cases
# ===========================================================================


class TestGeneralEdgeCases:
    def test_first_match_wins(self) -> None:
        """When two rules match the same context, the first one wins."""
        rules = [
            {
                "id": "first",
                "match": {"event": "tool_call"},
                "behavior": {"kind": "step.resource", "verb": "GET"},
            },
            {
                "id": "second",
                "match": {"event": "tool_call"},
                "behavior": {"kind": "step.resource", "verb": "POST"},
            },
        ]
        result = BehaviorTemplate({"rules": rules}).match({"event": "tool_call"})
        assert result is not None
        assert result["verb"] == "GET"

    def test_unknown_event_falls_to_default(self) -> None:
        """Context that matches no specific rule falls to the empty-match
        catch-all, producing step.unknown.
        """
        rules = [
            {
                "id": "model",
                "match": {"event": "on_llm_start"},
                "behavior": {"kind": "step.model"},
            },
            {
                "id": "fallback",
                "match": {},
                "behavior": {"kind": "step.unknown"},
            },
        ]
        result = BehaviorTemplate({"rules": rules}).match({"event": "something_completely_different"})
        assert result is not None
        assert result["kind"] == "step.unknown"
