# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Mapping-layer tests: ``to_behavior`` on captured events, no server, no runner.

These feed :class:`Hook` objects straight to the pure mapping functions and
assert the AAG :class:`Behavior` they produce. Every fixture that names a
``steps/*`` method is validated against the vendored ACS hook schema, so a
mapping is only ever asserted on an envelope a conforming shim could send.

The one mapping that depends on task state, a non-message ``agentTrigger``, is
asserted by driving real hooks through the Guardian instead.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from kyvvu_engine import ActionKind, Verb

from kyvvu_acs.acs import schemas
from kyvvu_acs.acs.decider import Hook
from kyvvu_acs.mapping import (
    IGNORED_METHODS,
    build_context,
    declared_tool_names,
    is_message_trigger,
    to_behavior,
)
from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks


def test_declared_tool_names_lists_the_literal_template_tools() -> None:
    """The declared allowlist parses the template's name_pattern alternations.

    It must be non-empty, carry the familiar tool literals, preserve order with
    no duplicates, and never leak a regex metacharacter token.
    """
    names = declared_tool_names()
    assert names, "expected a non-empty declared-tool list"
    for expected in ("bash", "read", "write"):
        assert expected in names, f"{expected!r} missing from {names}"
    assert len(names) == len(set(names)), "declared tools must be de-duplicated"
    for name in names:
        assert name.replace("_", "").isalnum(), f"not a literal tool token: {name!r}"


def hook(method: str, payload: dict[str, Any], *, request_id: str = "r1") -> Hook:
    """Build a :class:`Hook`, validating a known ``steps/*`` payload first."""
    envelope = {
        "jsonrpc": "2.0", "method": method, "id": "i",
        "params": {
            "acs_version": "0.1.0", "request_id": "6b1f2c9e-4d7a-4e3b-8a51-9c0d2e7f1a36",
            "timestamp": "2026-01-01T00:00:00Z",
            "metadata": {"agent_id": "a", "session_id": "6b1f2c9e-4d7a-4e3b-8a51-9c0d2e7f1a36"},
            "payload": payload,
        },
    }
    if method in schemas.supported_methods():
        assert schemas.validate(method, envelope) is None, f"invalid {method} fixture"
    return Hook(method=method, session_id="s", agent_id="a", request_id=request_id,
                timestamp="2026-01-01T00:00:00Z", payload=payload)


def mapped(method: str, payload: dict[str, Any]) -> Any:
    return to_behavior(hook(method, payload), task_id="t", seq=1)


# ── The exec/command bug (#896 §2) ───────────────────────────────────────────


def test_bash_with_command_argument_is_exec_with_command() -> None:
    """A Bash call whose command is an argument (no raw_command) maps to exec."""
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "rm -rf /"}}})
    assert b.kind == ActionKind.step_exec
    assert b.properties["command"] == "rm -rf /"


def test_capability_process_execute_reads_cmd_argument() -> None:
    """process.execute with the command under a 'cmd' argument still fills command."""
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": "run"}, "capability": "process.execute",
                "arguments": {"cmd": {"value": "rm -rf /"}}})
    assert b.kind == ActionKind.step_exec
    assert b.properties["command"] == "rm -rf /"


def test_raw_command_still_wins() -> None:
    """An explicit raw_command is used verbatim."""
    ctx = build_context(hook("steps/toolCallRequest",
                             {"tool": {"name": "Bash"}, "raw_command": "ls -la",
                              "arguments": {"command": {"value": "ignored"}}}))
    assert ctx["command"] == "ls -la"


# ── trigger_type (#896 §2) ────────────────────────────────────────────────────


def test_user_message_trigger_is_step_message_get() -> None:
    """A schema-valid agentTrigger with trigger_type=user_message is step.message GET."""
    b = mapped("steps/agentTrigger", {"trigger_type": "user_message"})
    assert b.kind == ActionKind.step_message
    assert b.verb == Verb.GET


@pytest.mark.parametrize("trigger_type", ["scheduled", "external_event", "a2a_inbound", "system"])
def test_non_message_trigger_is_task_start_or_inbound_message(trigger_type: str, tmp_path: Path) -> None:
    """A non-message trigger opens the task when none is open; otherwise it is a step.message GET on its channel."""
    assert not is_message_trigger({"trigger_type": trigger_type})

    opening = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "opening", trace_path=tmp_path / "opening.jsonl")
    with opening.client:
        assert opening.post("steps/agentTrigger", {"trigger_type": trigger_type})["decision"] == "allow"
        opened = [step for step in opening.trace() if "seq" in step]
    assert [step["kind"] for step in opened] == ["task.start", "task.end"], opened

    continuing = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path / "continuing", trace_path=tmp_path / "continuing.jsonl")
    request_id = str(uuid.uuid4())
    with continuing.client:
        assert continuing.post("steps/sessionStart", {})["decision"] == "allow"
        trigger = continuing.post("steps/agentTrigger", {"trigger_type": trigger_type}, request_id=request_id)
        assert trigger["decision"] == "allow", trigger
        continued = [step for step in continuing.trace() if "seq" in step]
    assert [step["kind"] for step in continued] == ["task.start", "step.message", "task.end"], continued
    message = continued[1]
    assert (message["verb"], message["action_id"]) == ("GET", request_id), message
    assert message["properties"]["message"]["channel"] == trigger_type, message


# ── task.end / task.error split (#896 §2) ─────────────────────────────────────


@pytest.mark.parametrize("reason", ["error", "timeout"])
def test_session_end_error_reasons(reason: str) -> None:
    assert mapped("steps/sessionEnd", {"reason": reason}).kind == ActionKind.task_error


@pytest.mark.parametrize("reason", ["completed", "cancelled", "abandoned"])
def test_session_end_clean_reasons(reason: str) -> None:
    assert mapped("steps/sessionEnd", {"reason": reason}).kind == ActionKind.task_end


@pytest.mark.parametrize("outcome,kind", [
    ("failed", ActionKind.task_error),
    ("timeout", ActionKind.task_error),
    ("completed", ActionKind.task_end),
    ("cancelled", ActionKind.task_end),
    ("denied_at_spawn", ActionKind.task_end),
])
def test_subagent_stop_outcomes(outcome: str, kind: ActionKind) -> None:
    subagent = "0f6e2b8c-3a1d-4c5e-9b7f-2d8a4e6c1b30"
    b = mapped("steps/subagentStop", {"subagent_session_id": subagent, "outcome": outcome})
    assert b.kind == kind


# ── Tool-name classes and capabilities (#896 §2 coverage) ─────────────────────


@pytest.mark.parametrize("name", ["Read", "read_file", "Glob", "Grep"])
def test_read_class_is_resource_get(name: str) -> None:
    b = mapped("steps/toolCallRequest", {"tool": {"name": name}, "arguments": {"path": {"value": "/x"}}})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.GET


@pytest.mark.parametrize("name", ["write_file", "Write"])
def test_write_class_is_resource_post(name: str) -> None:
    b = mapped("steps/toolCallRequest", {"tool": {"name": name}, "arguments": {"path": {"value": "/x"}}})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.POST


@pytest.mark.parametrize("name", ["run_shell", "shell", "bash"])
def test_exec_class(name: str) -> None:
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": name}, "raw_command": "echo hi", "arguments": {"command": {"value": "echo hi"}}})
    assert b.kind == ActionKind.step_exec


@pytest.mark.parametrize("name", ["WebSearch", "WebFetch", "fetch"])
def test_web_class_is_external_resource(name: str) -> None:
    b = mapped("steps/toolCallRequest", {"tool": {"name": name}, "arguments": {"url": {"value": "https://x.test/"}}})
    assert b.kind == ActionKind.step_resource
    assert b.properties["target"]["trust"] == "external"


@pytest.mark.parametrize("capability,verb", [
    ("filesystem.read", Verb.GET),
    ("filesystem.write", Verb.POST),
    ("filesystem.delete", Verb.DELETE),
])
def test_filesystem_capabilities(capability: str, verb: Verb) -> None:
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": "fs"}, "capability": capability, "arguments": {"path": {"value": "/x"}}})
    assert b.kind == ActionKind.step_resource and b.verb == verb


# ── MCP (#896 §2) ─────────────────────────────────────────────────────────────


def test_mcp_tools_call_derives_verb() -> None:
    b = mapped("protocols/MCP/tools/call", {"params": {"name": "write_note"}, "server": "s"})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.POST


@pytest.mark.parametrize(
    ("tool", "verb"),
    [
        ("add_comment", Verb.POST),
        ("push_files", Verb.POST),
        ("post_message", Verb.POST),
        ("send_email", Verb.POST),
        ("github_add_comment", Verb.POST),
        ("Update_Issue", Verb.PATCH),
        ("delete_file", Verb.DELETE),
        ("get_forecast", Verb.GET),
    ],
)
def test_mcp_tools_call_classifies_writes_by_name(tool: str, verb: Verb) -> None:
    """tools/call takes its verb from the shared write list kyvvu-claude also uses (#987)."""
    b = mapped("protocols/MCP/tools/call", {"params": {"name": tool}, "server": "s"})
    assert b.kind == ActionKind.step_resource and b.verb == verb


def test_mcp_resources_read_is_get() -> None:
    b = mapped("protocols/MCP/resources/read", {"server": "s"})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.GET


def test_mcp_other_method_is_resource_get() -> None:
    """A protocols/MCP/* method other than tools/call or resources/read is resource GET (#896)."""
    b = mapped("protocols/MCP/prompts/list", {"server": "s"})
    assert b.kind == ActionKind.step_resource and b.verb == Verb.GET


# ── Secret classification (value-conditional Python remainder) ────────────────


@pytest.mark.parametrize("path", ["/app/.env", "/k/id.pem", "/s/api.key", "/x/.netrc"])
def test_secret_file_is_classified(path: str) -> None:
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": "Read"}, "capability": "filesystem.read", "arguments": {"path": {"value": path}}})
    assert b.properties["data"]["classification"] == "secret"


def test_non_secret_file_is_not_classified() -> None:
    b = mapped("steps/toolCallRequest",
               {"tool": {"name": "Read"}, "capability": "filesystem.read",
                "arguments": {"path": {"value": "/x/README.md"}}})
    assert "data" not in b.properties


# ── Result output truncation + IGNORED_METHODS ────────────────────────────────


def test_tool_call_result_truncates_output() -> None:
    big = "x" * 3000
    b = mapped("steps/toolCallResult",
               {"tool": {"name": "Bash"}, "exit_status": "success", "outputs": [{"value": big}]})
    assert b.output is not None
    assert "truncated" in b.output["raw"]


def test_ignored_methods_are_the_four_turn_and_compact_hooks() -> None:
    assert set(IGNORED_METHODS) == {"turnStart", "turnEnd", "preCompact", "postCompact"}
