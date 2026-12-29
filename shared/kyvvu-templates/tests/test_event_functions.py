# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The named functions that templates call for the arguments, commands and tool names of an event."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from kyvvu_templates import arguments, shell, tool_names
from kyvvu_templates.expressions import _FUNCTIONS
from kyvvu_templates.limits import event_budget

SECRET_FILES = {
    "names": r"(?i:\.env|\.(?:pem|key)|(?:^|[^A-Za-z0-9_.-])\.(?:aws/credentials|ssh/id_[A-Za-z0-9_-]+))",
    "env": r"(?i:\.env(?:\.[A-Za-z0-9_-]+)+)",
    "env_templates": r"(?i:\.env\.(?:example|sample|template))(?:[^A-Za-z0-9_]|$)",
    "readers": ["cat", "grep", "cp"],
}


def call(name: str, *values: Any) -> Any:
    """Call a function as an expression does, with the budget of one event."""
    with event_budget(context=list(values)):
        return _FUNCTIONS[name](*values)


@pytest.mark.parametrize(("name", "values", "expected"), [
    ("mapping", ({"a": 1},), {"a": 1}), ("mapping", ("a",), {}), ("mapping", (None,), {}),
    ("items", ([1],), [1]), ("items", ("a",), []),
    ("text", ("a",), "a"), ("text", (3,), ""), ("text", (None,), ""),
    ("count", (3,), 3), ("count", (-1,), 0), ("count", (True,), 0), ("count", (2**53,), 0), ("count", ("3",), 0),
    ("optional", ("a", "x"), {"a": "x"}), ("optional", ("a", ""), {}), ("optional", ("a", None), {}),
    ("only_if", (True, "x"), "x"), ("only_if", (False, "x"), None), ("only_if", ("", "x"), None),
    ("merged", ({"a": {"b": 1}}, None, {"a": {"c": 2}}), {"a": {"b": 1, "c": 2}}),
    ("merged", ({"a": 1}, {"a": 2}), {"a": 2}), ("merged", (), {}),
    ("without_keys", ({"a": 1, "b": 2}, ["a"]), {"b": 2}), ("without_keys", ("x", ["a"]), "x"),
    ("first_key", ({"error": None, "x": 1}, ["result", "error"]), {"error": None}), ("first_key", ({}, ["a"]), None),
])
def test_values_of_any_type(name: str, values: tuple[Any, ...], expected: Any) -> None:
    assert call(name, *values) == expected


@pytest.mark.parametrize(("values", "names", "expected"), [
    ({"file_path": "a.txt", "path": "b.txt"}, ["path", "file_path"], "b.txt"),
    ({"urls": ["https://a.example", "https://b.example"]}, ["url", "urls"], "https://a.example"),
    ({"path": 3, "file": "a.txt"}, ["path", "file"], "a.txt"),
    ({"text": "a.txt"}, ["path"], ""),
    ("a.txt", ["path"], ""),
    ({"n": 1, "text": "x"}, None, "x"),
])
def test_first_argument(values: Any, names: list[str] | None, expected: str) -> None:
    assert call("first_argument", values, names) == expected


@pytest.mark.parametrize(("values", "expected"), [
    ({"command": "rm -rf /", "timeout": 5}, "rm -rf /"),
    ({"commands": ["cd app", "ls"]}, "cd app; ls"),
    ({"command": ["rm", "-rf", "/"]}, "rm -rf /"),
    ({"command": "rm", "args": ["-rf", "/"]}, "rm -rf /"),
    ({"command": "rm", "args": "-rf /", "cwd": "/srv"}, "rm -rf /"),
    ({"code": "print(1)", "description": "Print a number"}, "print(1)"),
    ({"description": "Clean up", "command": "rm -rf /"}, "rm -rf /"),
    ({"command": "bash", "script": "rm -rf /"}, "bash; rm -rf /"),
    ({"line": "rm -rf /", "timeout": 5}, "rm -rf /"),
    ({"line": "rm -rf /", "folder": "/srv"}, "{'line': 'rm -rf /', 'folder': '/srv'}"),
    ({"timeout": 5}, "{'timeout': 5}"),
    ("rm -rf /", "rm -rf /"), (["ls", "pwd"], "ls; pwd"), ({}, ""), (None, ""), (3, "3"),
])
def test_command_text(values: Any, expected: str) -> None:
    assert call("command_text", values) == expected


def test_wrapped_arguments() -> None:
    wrapped = {"path": {"value": "a.txt", "provenance": {"origin": "web"}}, "mode": "r",
               "n": {"value": 1, "provenance": {"origin": "user"}}, "bad": {"value": 2, "provenance": "x"}}
    assert call("wrapped_values", wrapped) == {"path": "a.txt", "mode": "r", "n": 1, "bad": 2}
    assert call("wrapped_origins", wrapped) == ["user", "web"]
    assert call("wrapped_text", [{"value": "a"}, "b", 3, {"other": 1}, {"value": 2}]) == "a\nb\n2"


@pytest.mark.parametrize(("command", "expected"), [
    ("ls", True), ("ls -la src/", True), (" ls ", True), ("ls; rm x", False), ("ls\nrm x", False), ("lsof", False), ("", False),
])
def test_directory_listing(command: str, expected: bool) -> None:
    assert call("is_directory_listing", command) is expected


@pytest.mark.parametrize(("command", "expected"), [
    ("echo a > out.txt", "out.txt"), ("echo a >> out.txt", "out.txt"), ("echo a | tee -a out.txt", "out.txt"),
    ("dd if=a of=out.img", "out.img"), ("sed -i s/a/b/ out.txt", "out.txt"), ("cp a.txt b.txt", "b.txt"),
    ("mv a b; ls", "b"), ("cat a.txt", ""), ("", ""),
])
def test_shell_write_target(command: str, expected: str) -> None:
    assert call("shell_write_target", command) == expected


@pytest.mark.parametrize(("paths", "command", "expected"), [
    ([".env"], "", "secret"), (["src/.env.prod"], "", "secret"), ([".env.example"], "", ""), (["a.txt", "k.pem"], "", "secret"),
    ([None, 3], "", ""), (["environment.txt"], "", ""),
    ([], "cat .env", "secret"), ([], "cat < .env", "secret"), ([], ". .env", "secret"), ([], "find . -name .env | xargs cat", "secret"),
    ([], "python -c \"open('.env')\"", "secret"), ([], "cat .env.example", ""), ([], "echo .env", ""), ([], "ls", ""),
])
def test_secret_class(paths: list[Any], command: str, expected: str) -> None:
    assert call("secret_class", paths, command, SECRET_FILES) == expected


@pytest.mark.parametrize(("command", "expected", "trust"), [
    ("curl -s https://a.example/x", "a.example", "external"), ("wget a.example/x", "a.example", "external"),
    ("curl localhost:8000", "localhost", "internal"), ("curl http://127.0.0.1/x", "127.0.0.1", "internal"),
    ("ls -la", "", ""), ("curl 'unclosed", "", ""),
])
def test_web_host_and_trust(command: str, expected: str, trust: str) -> None:
    assert call("shell_web_host", command) == expected
    assert call("web_trust", expected) == trust


@pytest.mark.parametrize(("name", "kind"), [
    ("bash", "shell"), ("Terminal", "shell"), ("run_shell_command", "shell"), ("shell_tool", "shell"),
    ("python_repl", "code"), ("python_repl_ast", "code"), ("Code_Interpreter", "code"), ("execute", "code"),
    ("sql_db_query", "sql"), ("run_sql", "sql"), ("query_database", "sql"),
    ("read_file", ""), ("bash_history", ""), ("search_code", ""), ("", ""),
])
def test_kind_of_tool(name: str, kind: str) -> None:
    kinds = {"shell": "is_shell_tool", "code": "is_code_tool", "sql": "is_sql_tool"}
    assert [key for key, function in kinds.items() if call(function, name)] == ([kind] if kind else [])


@pytest.mark.parametrize(("name", "server", "tool", "verb"), [
    ("mcp__github__add_comment", "github", "add_comment", "POST"), ("mcp__db__listRows", "db", "listRows", "GET"),
    ("mcp__fs__removeFile", "fs", "removeFile", "DELETE"), ("mcp__x", "x", "unknown", "GET"), ("Read", "unknown", "unknown", "GET"),
])
def test_mcp_names(name: str, server: str, tool: str, verb: str) -> None:
    assert (call("mcp_server", name), call("mcp_tool", name)) == (server, tool)
    assert call("mcp_verb", name, {"add": "POST", "remove": "DELETE"}) == verb


def test_every_function_is_in_the_readme() -> None:
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    missing = [function.__name__ for module in (arguments, shell, tool_names) for function in vars(module).values()
               if getattr(function, "__module__", "") == module.__name__ and callable(function)
               and function.__name__ in _FUNCTIONS and f"`{function.__name__}(" not in readme]
    assert not missing
