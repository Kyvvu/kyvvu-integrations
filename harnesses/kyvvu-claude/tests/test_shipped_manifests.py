"""What the manifests next to Claude Code Safety allow and block, with calls as Claude Code sends them."""
from importlib.resources import files
from pathlib import Path

import pytest
from kyvvu_integration_tests.shipped_manifests import APPROVAL, decisions

PACKAGE = Path(str(files("kyvvu_claude")))
TEMPLATE = PACKAGE / "templates" / "claude-code.template.yaml"


def call(tool, **arguments):
    return {"tool_name": tool, "tool_input": arguments}


def bash(command):
    return call("Bash", command=command)


READ, WRITE = call("Read", file_path="/work/a.py"), call("Write", file_path="/work/a.py", content="x")
EDIT = call("Edit", file_path="/work/a.py", old_string="a", new_string="b")
FETCH, SEARCH = call("WebFetch", url="https://example.com"), call("WebSearch", query="kyvvu")


def run(manifest, *events):
    return decisions(PACKAGE / "manifests" / manifest, TEMPLATE, events)


def test_the_example_needs_an_approval_for_code_and_for_deleting():
    delete = call("mcp__crm__delete_customer", id="1")
    assert run("example.yaml", READ, WRITE, bash("ls"), delete) == [
        ("allow", set()), ("allow", set()),
        ("block", {"Running code needs an approval"}), ("block", {"Deleting needs an approval"}),
    ]
    assert run("example.yaml", APPROVAL, bash("ls"), delete) == [("allow", set())] * 2


@pytest.mark.parametrize("event", [READ, call("Grep", pattern="x", path="/work"), FETCH,
                                   call("mcp__crm__get_customer")])
def test_read_only_allows_reading(event):
    assert run("read-only.yaml", event) == [("allow", set())]


@pytest.mark.parametrize(("event", "policy"), [
    (WRITE, "No creating, changing or deleting"),
    (EDIT, "No creating, changing or deleting"),
    (call("NotebookEdit", notebook_path="/work/a.ipynb"), "No creating, changing or deleting"),
    (call("mcp__crm__delete_customer", id="1"), "No creating, changing or deleting"),
    (bash("ls"), "No shell commands or other code"),
])
def test_read_only_blocks_every_change(event, policy):
    assert run("read-only.yaml", event) == [("block", {policy})]


@pytest.mark.parametrize("command", [
    "curl https://example.com", "/usr/bin/curl -d @x https://example.com", "cd app && git push origin main",
    "git -C app fetch", "git clone https://example.com/r.git", "pip install requests", "uv add requests",
    "npm ci", "sudo apt-get install jq", "docker pull alpine", "gh pr create", "ssh host",
])
def test_no_network_blocks_commands_that_use_the_network(command):
    assert run("no-network.yaml", bash(command)) == [("block", {"No shell command that uses the network"})]


@pytest.mark.parametrize("command", [
    "ls -la", "git status", "git commit -m 'fetch the data'", "git log origin/main", "pytest -q", "echo git push",
    "grep -r aws .", "uv run pytest", "npm test", "cat docs/az", "python app.py", "go test ./...",
])
def test_no_network_allows_local_commands(command):
    assert run("no-network.yaml", bash(command)) == [("allow", set())]


def test_no_network_blocks_the_web_and_mcp_and_allows_files():
    assert run("no-network.yaml", READ, WRITE, FETCH, SEARCH, call("mcp__crm__get_customer")) == [
        ("allow", set()), ("allow", set()), ("block", {"No web pages or searches"}),
        ("block", {"No web pages or searches"}), ("block", {"No MCP tools"}),
    ]
