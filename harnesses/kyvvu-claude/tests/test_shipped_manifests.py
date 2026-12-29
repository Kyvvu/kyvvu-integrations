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
    "ls\ngit push", "curl https://example.com",
    "/usr/bin/curl -d @x https://example.com", "cd app && git push origin main",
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


@pytest.mark.parametrize(("command", "policy"), [
    ("ls\nrm -rf /", "No recursive delete of root"),
    ("cd app\n  git push --force origin main", "No force push to main or master"),
    ("ls\necho x >> ~/.bashrc", "No shell write to credential stores or shell start-up files"),
    # Text that looks like a command on a line of its own is blocked too. The manifest says so.
    ("git commit -m 'Explain the risk:\nrm -rf / deletes everything'", "No recursive delete of root"),
])
def test_the_safety_manifest_reads_every_line(command, policy):
    decision, policies = run("claude-code-safety.yaml", bash(command))[0]
    assert (decision, policy in policies) == ("block", True)


@pytest.mark.parametrize("command", [
    "ls\npytest -q", "git commit -m 'Remove rm -rf /'", "echo rm -rf /", "rm -rf build\nls /",
])
def test_the_safety_manifest_allows_other_lines(command):
    assert run("claude-code-safety.yaml", bash(command)) == [("allow", set())]
