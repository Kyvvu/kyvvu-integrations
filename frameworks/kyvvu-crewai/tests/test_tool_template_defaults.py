"""How the shipped CrewAI template records tools and model calls."""

import pytest

from kyvvu.templates import load


def test_the_name_of_a_tool_decides_its_verb() -> None:
    template = load("crewai")
    tool_rules = [
        rule for rule in template.rules
        if rule.get("match", {}).get("event") == "tool_usage_started"
    ]
    assert [rule["id"] for rule in tool_rules] == [
        "tool_shell_write", "tool_shell", "tool_code", "tool_sql", "tool_url", "tool_file_writer", "tool_file",
        "tool_default",
    ]
    for name, verb in (("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST")):
        behavior = template.match({"event": "tool_usage_started", "name": name})
        assert behavior is not None
        assert behavior["kind"] == "step.resource"
        assert behavior["verb"] == verb


@pytest.mark.parametrize(("name", "arguments", "command"), [
    ("code_interpreter", {"code": "print(1)"}, "print(1)"),
    ("terminal", {"commands": ["cd app", "rm -rf /"]}, "cd app; rm -rf /"),
    ("bash", {"command": "ls", "timeout": 5}, "ls"),
    ("bash", {"command": "ls", "folder": "/work"}, "ls"),
])
def test_a_code_tool_is_an_execution_with_its_command(name: str, arguments: dict[str, object], command: str) -> None:
    behavior = load("crewai").match({"event": "tool_usage_started", "name": name, "input": arguments})
    assert behavior is not None
    assert behavior["kind"] == "step.exec"
    assert behavior["properties"] == {"command": command}


@pytest.mark.parametrize(("statement", "verb"), [("SELECT 1", "GET"), ("DROP TABLE customers", "DELETE")])
def test_the_statement_decides_the_verb_of_a_sql_tool(statement: str, verb: str) -> None:
    behavior = load("crewai").match(
        {"event": "tool_usage_started", "name": "nl2sql_tool", "input": {"sql_query": statement}})
    assert behavior is not None
    assert (behavior["kind"], behavior["verb"]) == ("step.resource", verb)
    assert behavior["properties"]["target"]["resource_type"] == "database"


def test_the_file_writer_has_its_folder_in_another_argument() -> None:
    arguments = {"directory": "out", "filename": "report.md", "content": "text"}
    behavior = load("crewai").match({"event": "tool_usage_started", "name": "file_writer_tool", "input": arguments})
    assert behavior is not None
    assert behavior["properties"] == {"target": {"resource_type": "file", "host": "out/report.md"}}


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
