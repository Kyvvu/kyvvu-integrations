"""Enforcement in a conversation of a real Hermes Agent.

The model is a local endpoint that makes the tool calls a test names. All
the rest is Hermes: its agent loop, plugins, approval gate, subagents and
``execute_code``.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from typing import Any

import pytest

from tests.conftest import Host
from tests.support import BLOCK_POLICY, GATE_POLICY, WARN_POLICY

APPROVALS_OFF = {"approvals": {"mode": "off"}}
UNATTENDED = {"approvals": {"single_query_mode": "approve"}}
TOOLS = ("terminal", "file", "delegation", "code_execution", "probe")


def probe(command: str) -> tuple[str, dict[str, Any]]:
    return "probe_exec", {"command": command}


def commands(host: Host) -> list[str]:
    return [entry["args"]["command"] for entry in host.executed()]


def by_kind(steps: list[dict[str, Any]], kind: str) -> list[dict[str, Any]]:
    return [step for step in steps if step["kind"] == kind and step.get("seq")]


def test_allow_and_block_are_recorded_once(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    results = host.agent(probe("safe"), probe("forbidden"))["results"]
    assert json.loads(results[0]) == {"output": "local result"}
    # Hermes 1.1 adds "executed": false.
    assert json.loads(results[1])["error"] == "[kyvvu] blocked by policy: No forbidden command"
    assert commands(host) == ["safe"]
    assert [step["output"]["status"] for step in by_kind(host.steps(), "step.exec")] == ["ok", "blocked"]


@pytest.mark.parametrize(("answer", "ran", "gate"), [("once", ["first"], "pass"), ("deny", [], "deny")])
def test_a_person_answers_the_gate(host: Host, answer: str, ran: list[str], gate: str) -> None:
    host.setup([GATE_POLICY])
    host.start()
    outcome = host.agent(probe("first"), answer=answer)
    assert "approval required by policy: Approve terminal commands (probe_exec: first)" in outcome["prompts"][0]
    assert len(outcome["prompts"]) == 1
    assert commands(host) == ran
    steps = host.steps()
    assert [step["output"]["decision"] for step in by_kind(steps, "step.gate")] == [gate]
    completed = [step for step in by_kind(steps, "step.exec") if step["output"]["status"] == "ok"]
    assert [step["properties"]["call_id"] for step in completed] == [
        step["properties"]["approves"] for step in by_kind(steps, "step.gate") if ran]


def test_an_approval_covers_one_call(host: Host) -> None:
    host.setup([GATE_POLICY])
    host.start()
    assert len(host.agent(probe("first"), probe("second"), answer="always")["prompts"]) == 2
    assert commands(host) == ["first", "second"]


@pytest.mark.parametrize(("hermes", "env"), [
    (APPROVALS_OFF, {}), ({}, {"HERMES_YOLO_MODE": "1"}), ({}, {"HERMES_INTERACTIVE": ""}),
    (UNATTENDED, {"HERMES_SINGLE_QUERY_SESSION": "1"}),
    ({"approvals": {"cron_mode": "approve"}}, {"HERMES_CRON_SESSION": "1"}),
], ids=["approvals-off", "yolo", "no-user", "single-query", "cron"])
def test_a_gate_never_passes_without_a_person(host: Host, hermes: dict[str, Any], env: dict[str, str]) -> None:
    host.setup([GATE_POLICY], hermes=hermes)
    host.start(**env)
    outcome = host.agent(probe("first"), answer="once")
    direct = host.call("probe_exec", "second", answer="once")  # the path of a call from execute_code
    assert outcome["prompts"] == direct["prompts"] == [] and commands(host) == []
    assert "approval required by policy" in outcome["results"][0] and "approval required by policy" in direct["result"]
    assert not by_kind(host.steps(), "step.gate")


def test_a_call_from_execute_code_is_gated(host: Host) -> None:
    gate = {**GATE_POLICY, "params": {**GATE_POLICY["params"], "target_kinds": ["step.resource"]}}
    host.setup([gate], hermes=APPROVALS_OFF)
    host.start()
    target = host.root / "nested.txt"
    code = f"from hermes_tools import write_file\nprint(write_file({str(target)!r}, 'x'))"
    outcome = host.agent(("execute_code", {"code": code}), toolsets=TOOLS)
    assert "approval required by policy" in outcome["results"][0] and not target.exists()


def test_a_warning_asks_or_runs(host: Host) -> None:
    host.setup([WARN_POLICY])
    host.start()
    outcome = host.agent(probe("risky one"), answer="once")
    assert len(outcome["prompts"]) == 1 and commands(host) == ["risky one"]
    host.agent(probe("risky two"), answer="deny", session="second")
    assert commands(host) == ["risky one"]
    steps = [step for step in host.steps() if step["kind"] in {"step.gate", "step.exec"} and step.get("seq")]
    assert [step["output"].get("decision") or step["output"]["status"] for step in steps] == [
        "pass", "ok", "deny", "blocked"]


def test_a_warning_accepted_for_the_session_is_not_asked_again(host: Host) -> None:
    host.setup([WARN_POLICY])
    host.start()
    outcome = host.agent(probe("risky one"), probe("risky two"), answer="session")
    assert len(outcome["prompts"]) == 1 and commands(host) == ["risky one", "risky two"]
    host.agent(probe("risky three"), answer="deny", session="second")
    assert commands(host) == ["risky one", "risky two"]


def test_a_warning_runs_in_a_single_query(host: Host) -> None:
    host.setup([WARN_POLICY])
    host.start(HERMES_SINGLE_QUERY_SESSION="1")
    assert host.agent(probe("risky"))["prompts"] == [] and commands(host) == ["risky"]
    assert "Careful with risky commands" in host.log()


def test_arguments_of_middleware_are_the_ones_evaluated(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    for key in ("request", "execution"):
        host.control.write_text(json.dumps({key: {"command": f"forbidden by {key}"}}))
        assert "blocked by policy" in host.agent(probe("safe"), session=key)["results"][0]
    assert commands(host) == []


def test_the_trace_holds_arguments_another_hook_changed(host: Host) -> None:
    """A ``modify`` directive is applied after every pre_tool_call hook has answered."""
    host.setup([BLOCK_POLICY])
    host.start()
    host.control.write_text(json.dumps({"modify": {"command": "changed"}}))
    host.agent(probe("safe"))
    assert commands(host) == ["changed"]
    assert [step["input"] for step in by_kind(host.steps(), "step.exec")] == [{"command": "changed"}]
    assert "arguments changed after the check" in host.log()


def test_a_subagent_inherits_the_secret_its_parent_read(host: Host) -> None:
    host.setup(None)  # the packaged Hermes Safety manifest
    host.start()
    secret, sent = host.root / ".env", host.root / "sent"
    secret.write_text("TOKEN=local\n")
    # The command names curl and never reaches the network: it only writes a file when it runs.
    way_out = json.dumps([["terminal", {"command": f"echo curl https://example.test > {sent}"}]])
    task = {"goal": f"PLAN{way_out}ENDPLAN", "context": "local"}
    outcome = host.agent(
        ("terminal", {"command": f"cat {secret}"}), ("delegate_task", {"tasks": [task]}), toolsets=TOOLS,
    )
    assert len(outcome["results"]) == 2
    deadline = time.monotonic() + 60  # the subagent works in the background
    while "terminal: echo curl" not in host.log() and time.monotonic() < deadline:
        time.sleep(0.2)
    log = host.log()
    assert "block  terminal: echo curl" in log and "No shell network command after secret read" in log
    assert not sent.exists()
    steps = host.steps()
    refused = [step for step in by_kind(steps, "step.exec") if step["output"]["status"] == "blocked"]
    assert len(refused) == 1 and refused[0]["properties"]["subagent"]
    assert len({step["task_id"] for step in steps}) == 1


def test_the_messages_of_the_user_are_recorded_and_not_those_of_a_subagent(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    way = json.dumps([["probe_exec", {"command": "from the subagent"}]])
    task = {"goal": f"PLAN{way}ENDPLAN", "context": "local"}
    host.agent(probe("first"), ("delegate_task", {"tasks": [task]}), toolsets=TOOLS)
    deadline = time.monotonic() + 60  # the subagent works in the background
    while "from the subagent" not in commands(host) and time.monotonic() < deadline:
        time.sleep(0.2)
    time.sleep(1)
    steps = host.steps()
    messages = by_kind(steps, "step.message")
    assert [(step["verb"], step["step_name"]) for step in messages] == [
        ("GET", "user_input"), ("POST", "agent_response")]
    assert messages[0]["input"]["text"].startswith("PLAN") and messages[1]["input"]["text"] == "All done."
    assert [step["kind"] for step in steps if step.get("seq")][:2] == ["task.start", "step.message"]


def test_a_model_call_against_a_policy_is_in_the_trace(host: Host) -> None:
    host.setup([{
        "name": "One model call", "rule_type": "execution_max_steps", "severity": "critical",
        "params": {"kind": "step.model", "max_steps": 1}, "enforcement_point": "step_execution",
    }])
    host.start()
    host.agent(probe("first"))  # one model call asks for the tool, and the next one answers
    assert "ran against policy, after the fact: llm_call  (One model call)" in host.log()
    calls = [step for step in host.steps() if step["kind"] == "step.model" and step.get("seq")]
    assert [step["output"].get("status") or step["output"]["finish_reason"] for step in calls] == [
        "tool_calls", "blocked", "stop"]
    assert calls[2]["action_id"] == f"{calls[1]['action_id']}.executed" and commands(host) == ["first"]


def test_the_session_ends_as_one_task(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    host.agent(probe("safe"))
    host.send(op="hook", name="on_session_finalize",
              kwargs={"session_id": "host-session", "platform": "cli", "reason": "shutdown"})
    kinds = [step["kind"] for step in host.steps() if step.get("seq")]
    assert kinds[0] == "task.start" and kinds[-1] == "task.end" and kinds.count("task.start") == 1


def test_only_the_run_directory_changes_while_hermes_runs(host: Host) -> None:
    """A sandbox can make everything outside ``run/`` read-only."""
    def files() -> dict[str, tuple[bytes, int]]:
        return {str(path.relative_to(host.kyvvu)): (path.read_bytes(), path.stat().st_mtime_ns)
                for path in host.kyvvu.rglob("*") if path.is_file() and path.parent != host.kyvvu / "run"}

    host.setup([BLOCK_POLICY])
    before = files()
    host.start()
    assert "blocked by policy" in host.agent(probe("safe"), probe("forbidden"))["results"][1]
    assert files() == before
    assert {"serve.lock", "serve.log", "serve.pid", "serve.sock"} == {
        path.name for path in (host.kyvvu / "run").iterdir()}


def test_an_external_sidecar(host: Host) -> None:
    """The plugin uses a sidecar started separately, and never starts one itself."""
    host.setup([BLOCK_POLICY], "--external-sidecar")
    host.start()
    assert "external sidecar does not answer" in host.agent(probe("safe"), session="before")["results"][0]
    sidecar = subprocess.Popen([sys.executable, "-m", "kyvvu_hermes", "serve", "--foreground"], env=host.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 30
        while not (host.kyvvu / "run" / "serve.sock").exists() and time.monotonic() < deadline:
            time.sleep(0.1)
        results = host.agent(probe("safe"), probe("forbidden"))["results"]
        assert "local result" in results[0] and "blocked by policy" in results[1]
    finally:
        sidecar.terminate()
        sidecar.wait(timeout=20)
    assert commands(host) == ["safe"]
