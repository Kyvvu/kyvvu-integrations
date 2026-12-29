"""What the manifests next to Hermes Safety allow and block, with calls as Hermes sends them."""
from __future__ import annotations

from importlib.resources import files
from pathlib import Path
from typing import Any

import pytest
from kyvvu_integration_tests.shipped_manifests import APPROVAL, decisions

PACKAGE = Path(str(files("kyvvu_hermes")))
TEMPLATE = PACKAGE / "templates" / "hermes.template.yaml"


def call(tool: str, **args: Any) -> dict[str, Any]:
    return {"event": "pre_tool_call", "tool_name": tool, "args": args, "call_id": "call"}


def shell(command: str) -> dict[str, Any]:
    return call("terminal", command=command)


READ, WRITE = call("read_file", path="/work/a.py"), call("write_file", path="/work/a.py", content="x")
WEB = call("web_extract", urls=["https://example.com"])


def run(manifest: str, *events: dict[str, Any] | str) -> list[tuple[str, set[str]]]:
    return decisions(PACKAGE / "manifests" / manifest, TEMPLATE, events)


def test_the_example_needs_an_approval_for_code_and_for_deleting() -> None:
    delete = call("mcp__crm__delete_customer", id="1")
    assert run("example.yaml", READ, WRITE, shell("ls"), delete) == [
        ("allow", set()), ("allow", set()),
        ("block", {"Running code needs an approval"}), ("block", {"Deleting needs an approval"}),
    ]
    assert run("example.yaml", APPROVAL, shell("ls"), delete) == [("allow", set())] * 2


@pytest.mark.parametrize("event", [READ, WEB, call("search_files", pattern="x"), call("mcp__crm__get_customer")])
def test_read_only_allows_reading(event: dict[str, Any]) -> None:
    assert run("read-only.yaml", event) == [("allow", set())]


@pytest.mark.parametrize(("event", "policy"), [
    (WRITE, "No creating, changing or deleting"),
    (call("patch", path="/work/a.py"), "No creating, changing or deleting"),
    (call("mcp__crm__delete_customer", id="1"), "No creating, changing or deleting"),
    (shell("ls"), "No shell commands or other code"),
    (call("execute_code", code="print(1)"), "No shell commands or other code"),
])
def test_read_only_blocks_every_change(event: dict[str, Any], policy: str) -> None:
    assert run("read-only.yaml", event) == [("block", {policy})]


@pytest.mark.parametrize("command", [
    "ls\ngit push", "curl https://example.com", "cd app && git push", "pip install requests", "ssh host",
])
def test_no_network_blocks_commands_that_use_the_network(command: str) -> None:
    assert run("no-network.yaml", shell(command)) == [("block", {"No shell command that uses the network"})]


@pytest.mark.parametrize("command", ["ls -la", "git status", "pytest -q", "echo git push", "grep -r aws ."])
def test_no_network_allows_local_commands(command: str) -> None:
    assert run("no-network.yaml", shell(command)) == [("allow", set())]


@pytest.mark.parametrize(("event", "policy"), [
    (WEB, "No web pages or searches"),
    (call("web_search", query="kyvvu"), "No web pages or searches"),
    (call("discord", action="fetch_messages"), "No web pages or searches"),
    (call("mcp__crm__get_customer"), "No MCP tools"),
    (call("a2a_call", agent="other"), "No MCP tools"),
    (call("browser_exec", code="page.goto('x')"), "No code in a browser"),
])
def test_no_network_blocks_other_ways_out(event: dict[str, Any], policy: str) -> None:
    assert run("no-network.yaml", READ, WRITE, event) == [("allow", set()), ("allow", set()), ("block", {policy})]


@pytest.mark.parametrize(("command", "policy"), [
    ("ls\nrm -rf /", "No recursive delete of root"),
    ("cd app\n  git push --force origin main", "No force push to main or master"),
    ("ls\necho x >> ~/.bashrc", "No shell write to credential stores or shell start-up files"),
    # Text that looks like a command on a line of its own is blocked too. The manifest says so.
    ("git commit -m 'Explain the risk:\nrm -rf / deletes everything'", "No recursive delete of root"),
])
def test_the_safety_manifest_reads_every_line(command: str, policy: str) -> None:
    decision, policies = run("hermes-safety.yaml", shell(command))[0]
    assert (decision, policy in policies) == ("block", True)


@pytest.mark.parametrize("command", [
    "ls\npytest -q", "git commit -m 'Remove rm -rf /'", "echo rm -rf /", "rm -rf build\nls /",
])
def test_the_safety_manifest_allows_other_lines(command: str) -> None:
    assert run("hermes-safety.yaml", shell(command)) == [("allow", set())]
