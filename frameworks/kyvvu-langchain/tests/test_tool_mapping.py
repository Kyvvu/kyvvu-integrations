"""The kind and verb of LangChain's tools, and what the example manifest does with them."""
from __future__ import annotations

from contextlib import nullcontext
from importlib.resources import files
from typing import Any
from uuid import uuid4

import pytest
from langchain_core.callbacks import CallbackManager
from langchain_core.tools import StructuredTool

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.templates import load
from kyvvu_langchain import KyvvuLangChainHandler

EXAMPLE = files("kyvvu_langchain") / "manifests" / "example.yaml"


def mapped(name: str, tool_input: Any = "") -> dict[str, Any]:
    behavior = load("langchain").match({"event": "on_tool_start", "name": name, "input": tool_input})
    assert behavior is not None
    return behavior


@pytest.mark.parametrize("name", [
    "terminal", "shell", "bash", "Python_REPL", "python_repl_ast", "code_interpreter", "execute", "run_command",
])
def test_a_code_tool_is_an_execution(name):
    behavior = mapped(name, "ls")
    assert (behavior["kind"], behavior.get("verb")) == ("step.exec", None)
    assert behavior["properties"] == {"command": "ls"}


@pytest.mark.parametrize(("arguments", "command"), [
    ({"command": "rm -rf /"}, "rm -rf /"),
    ({"commands": ["cd app", "git reset --hard"]}, "cd app; git reset --hard"),
    ({"query": "print('a')"}, "print('a')"),
    ({"command": "rm -rf /", "timeout": 5, "background": False}, "rm -rf /"),
    ({"timeout": 5, "command": "rm -rf /"}, "rm -rf /"),
    ({"description": "Clean up", "command": "rm -rf /"}, "rm -rf /"),
    ({"command": "ls', 'x': 1; rm -rf /"}, "ls', 'x': 1; rm -rf /"),
    # Without a known name, two arguments that are text both stay, so nothing is hidden from a policy.
    ({"line": "rm -rf /", "folder": "/work"}, "{'line': 'rm -rf /', 'folder': '/work'}"),
    # A tool with one text has no names.
    ("rm -rf /", "rm -rf /"),
])
def test_the_command_is_recorded_without_the_text_around_it(arguments, command):
    assert mapped("terminal", arguments)["properties"]["command"] == command


@pytest.mark.parametrize("name", [
    "search_python_docs", "run_query", "execute_trade", "get_terminal_status", "delete_repl_session",
    "delete_code_interpreter",
])
def test_a_tool_with_a_similar_name_is_not_an_execution(name):
    assert mapped(name)["kind"] == "step.resource"


@pytest.mark.parametrize(("arguments", "verb"), [
    ({"query": "SELECT * FROM customers"}, "GET"),
    ({"query": "SELECT 1;\nDROP TABLE customers"}, "DELETE"),
    # An argument that the tool does not have cannot hide the statement.
    ({"sql": "DROP TABLE customers", "query": "SELECT 1"}, "DELETE"),
])
def test_the_statement_decides_the_verb_of_a_sql_query(arguments, verb):
    behavior = mapped("sql_db_query", arguments)
    assert (behavior["kind"], behavior["verb"]) == ("step.resource", verb)


@pytest.mark.parametrize(("name", "arguments", "verb"), [
    ("delete_sql_query", {"id": "5"}, "DELETE"),
    ("delete_sql_query", {"name": "select top customers"}, "DELETE"),
    ("remove_db_query", {"id": "select-1"}, "DELETE"),
    ("run_db_migration", {"file": "select.sql"}, "POST"),
    ("delete_code_interpreter", {"id": "5"}, "DELETE"),
])
def test_a_tool_that_runs_no_query_or_code_keeps_the_verb_of_its_name(name, arguments, verb):
    assert mapped(name, arguments)["verb"] == verb


@pytest.mark.parametrize("name", ["sql_db_list_tables", "sql_db_schema", "sql_db_query_checker"])
def test_the_other_tools_of_the_sql_toolkit_are_reads(name):
    assert mapped(name, "DROP TABLE customers")["verb"] == "GET"


def test_the_todo_list_is_the_agents_own_state():
    assert mapped("write_todos")["kind"] == "step.self"


@pytest.mark.parametrize(("name", "arguments", "policy"), [
    ("lookup_customer", {"id": "1"}, None),
    ("sql_db_query", {"query": "SELECT 1"}, None),
    ("delete_customer", {"id": "1"}, "Deleting needs an approval"),
    ("sql_db_query", {"query": "DROP TABLE customers"}, "Deleting needs an approval"),
    ("python_repl", {"code": "1"}, "Running code needs an approval"),
    ("terminal", {"commands": "ls"}, "Running code needs an approval"),
])
def test_the_example_manifest_blocks_before_the_body_runs(name, arguments, policy):
    ran: list[dict[str, str]] = []
    governed = StructuredTool(
        name=name, description="Run.", func=lambda **values: ran.append(values),
        args_schema={"type": "object", "properties": {key: {"type": "string"} for key in arguments}},
    )
    kv = Kyvvu(api_key="", agent_id="mapping", log_location="none", declared_tools=[name], policy_file=str(EXAMPLE))
    handler, root = KyvvuLangChainHandler(kv), uuid4()
    try:
        handler.on_chain_start({}, {}, run_id=root)
        with nullcontext() if policy is None else pytest.raises(KyvvuBlockedError, match=policy):
            governed.invoke(arguments, {"callbacks": CallbackManager([handler], parent_run_id=root)})
    finally:
        kv.runner.stop()
    assert ran == ([arguments] if policy is None else [])
