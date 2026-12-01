"""Shipped adapter templates treat tools as writes without guessing from names."""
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
def test_tool_templates_have_one_post_default_and_no_name_rules(
    template_name: str, tool_event: str,
) -> None:
    template = load(template_name)
    tool_rules = [rule for rule in template.rules if rule.get("match", {}).get("event") == tool_event]
    assert [rule["id"] for rule in tool_rules] == ["tool_default"]
    for name in ("search_kb", "get_and_delete_user", "refund_customer"):
        behavior = template.match({"event": tool_event, "name": name})
        assert behavior is not None
        assert behavior["kind"] == "step.resource"
        assert behavior["verb"] == "POST"


@pytest.mark.parametrize("template_name", ["langchain", "langgraph"])
def test_retriever_verb_remains_get(template_name: str) -> None:
    behavior = load(template_name).match({"event": "on_retriever_start", "name": "search_kb"})
    assert behavior is not None
    assert behavior["kind"] == "step.resource"
    assert behavior["verb"] == "GET"
