"""The shipped CrewAI template derives a tool's verb from its name, in one rule."""

from kyvvu.templates import load


def test_crewai_tool_template_has_one_rule_that_derives_the_verb() -> None:
    template = load("crewai")
    tool_rules = [
        rule for rule in template.rules
        if rule.get("match", {}).get("event") == "tool_usage_started"
    ]
    assert [rule["id"] for rule in tool_rules] == ["tool_default"]
    for name, verb in (("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST")):
        behavior = template.match({"event": "tool_usage_started", "name": name})
        assert behavior is not None
        assert behavior["kind"] == "step.resource"
        assert behavior["verb"] == verb


def test_crewai_model_template_uses_string_identity() -> None:
    behavior = load("crewai").match({"event": "llm_call_started", "name": "gpt-4o"})
    assert behavior is not None
    assert behavior["kind"] == "step.model"
    properties = behavior["properties"]
    assert properties["model"] == "gpt-4o"
    assert "provider" not in properties


def test_crewai_model_template_emits_no_verb() -> None:
    behavior = load("crewai").match({"event": "llm_call_started", "name": "generate"})
    assert behavior is not None
    assert behavior["kind"] == "step.model"
    assert behavior.get("verb") is None
