"""Shipped adapter templates derive a tool's verb from its name, in one rule."""
from __future__ import annotations

import pytest

from kyvvu.templates import load


@pytest.mark.parametrize(
    ("template_name", "tool_event"),
    [
        ("langchain", "on_tool_start"),
        ("langgraph", "on_tool_start"),
    ],
)
def test_tool_templates_have_one_rule_that_derives_the_verb(
    template_name: str, tool_event: str,
) -> None:
    template = load(template_name)
    tool_rules = [rule for rule in template.rules if rule.get("match", {}).get("event") == tool_event]
    assert [rule["id"] for rule in tool_rules] == ["tool_default"]
    for name, verb in (("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST")):
        behavior = template.match({"event": tool_event, "name": name})
        assert behavior is not None
        assert behavior["kind"] == "step.resource"
        assert behavior["verb"] == verb


@pytest.mark.parametrize("template_name", ["langchain", "langgraph"])
def test_retriever_verb_remains_get(template_name: str) -> None:
    behavior = load(template_name).match({"event": "on_retriever_start", "name": "search_kb"})
    assert behavior is not None
    assert behavior["kind"] == "step.resource"
    assert behavior["verb"] == "GET"
