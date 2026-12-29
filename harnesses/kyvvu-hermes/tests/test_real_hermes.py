"""Enforcement through a real Hermes Agent: its plugin manager, dispatcher,
middleware chain and approval gate, with the plugin installed by ``setup``.

The probe tools' bodies append to a log, so "did the body run" is observed.
"""
from __future__ import annotations

import json

from tests.conftest import Host
from tests.support import BLOCK_POLICY, GATE_POLICY, WARN_POLICY

MIB = 1024 * 1024


def commands(host: Host) -> list[str]:
    return [entry["args"]["command"] for entry in host.executed()]


def test_hermes_loads_the_plugin_and_enforces_allow_and_block(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    assert "kyvvu" in host.start()
    assert json.loads(host.call("probe_exec", "safe")["result"]) == {"output": "local result"}
    blocked = json.loads(host.call("probe_exec", "forbidden", call="call-2")["result"])
    assert blocked == {"error": "[kyvvu] blocked by policy: No forbidden command"}
    assert commands(host) == ["safe"]
    steps = host.steps()
    assert [step["kind"] for step in steps if step.get("seq")][:2] == ["task.start", "step.exec"]
    assert any(step["kind"] == "step.exec" and (step.get("output") or {}).get("status") == "blocked" for step in steps)


def test_final_arguments(host: Host) -> None:
    """A: what the tool body receives is what was evaluated, or the call is blocked."""
    host.setup([BLOCK_POLICY])
    host.start()
    # Rewritten before pre_tool_call: the rewritten arguments are evaluated.
    host.control.write_text(json.dumps({"request": {"command": "forbidden by request middleware"}}))
    assert "blocked by policy" in host.call("probe_exec", "safe", call="call-1")["result"]
    # Rewritten after pre_tool_call allowed the call: the last check sees the change.
    host.control.write_text(json.dumps({"execution": {"command": "forbidden by execution middleware"}}))
    assert "blocked by policy" in host.call("probe_exec", "safe", call="call-2")["result"]
    # A harmless rewrite runs once, with the rewritten arguments, as one recorded action.
    host.control.write_text(json.dumps({"execution": {"command": "safe rewritten"}}))
    assert "local result" in host.call("probe_exec", "safe", call="call-3")["result"]
    assert commands(host) == ["safe rewritten"]
    completed = [step for step in host.steps() if (step.get("output") or {}).get("status") == "ok"]
    assert [step["input"] for step in completed] == [{"command": "safe rewritten"}]


def test_allowed_input_executes(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    host.call("probe_exec", "safe")
    assert commands(host) == ["safe"]
    assert [step["input"] for step in host.steps() if (step.get("output") or {}).get("status") == "ok"] == [
        {"command": "safe"}]


def test_oversized_rewrite_is_denied(host: Host) -> None:
    """A+D: a safe argument rewritten into 1 MiB of padding and a forbidden suffix never runs."""
    host.setup([BLOCK_POLICY])
    host.start()
    host.control.write_text(json.dumps({"execution": {"command": "x" * MIB + " forbidden"}}))
    assert "[kyvvu]" in host.call("probe_exec", "safe")["result"]
    assert commands(host) == []


def test_action_bound_approval(host: Host) -> None:
    """B: an approval passes the gate for the call it was asked for, and no other."""
    host.setup([GATE_POLICY])
    host.start()
    approved = host.call("probe_exec", "first", call="call-1", answer="once")
    assert "local result" in approved["result"] and len(approved["prompts"]) == 1
    # "always" on one call approves nothing else: the next call is asked again, and declined.
    host.call("probe_exec", "second", call="call-2", answer="always")
    declined = host.call("probe_exec", "third", call="call-3", answer="deny")
    assert len(declined["prompts"]) == 1 and "local result" not in declined["result"]
    assert commands(host) == ["first", "second"]
    steps = host.steps()
    gates = [step for step in steps if step["kind"] == "step.gate"]
    assert [gate["output"]["decision"] for gate in gates] == ["pass", "pass", "deny"]
    ran = [step for step in steps if (step.get("output") or {}).get("status") == "ok"]
    assert [gate["properties"]["approves"] for gate in gates[:2]] == [step["properties"]["call_id"] for step in ran]
    assert len({gate["properties"]["approves"] for gate in gates}) == 3


def test_parallel_calls_do_not_share_an_approval(host: Host) -> None:
    host.setup([GATE_POLICY])
    host.start()
    answer = host.send(op="parallel", calls=[
        {"tool": "probe_exec", "args": {"command": "approved"}, "call": "call-a", "answer": "once"},
        {"tool": "probe_exec", "args": {"command": "declined"}, "call": "call-b", "answer": "deny"},
    ])
    assert "local result" in answer["results"][0] and "local result" not in answer["results"][1]
    assert commands(host) == ["approved"]


def test_approval_on_rewritten_arguments(host: Host) -> None:
    """A+B: under max_steps_since_gate 1 the approved call runs once, with its final arguments."""
    policy = {**GATE_POLICY, "params": {**GATE_POLICY["params"], "max_steps_since_gate": 1}}
    host.setup([policy])
    host.start()
    host.control.write_text(json.dumps({"request": {"command": "final"}}))
    assert "local result" in host.call("probe_exec", "proposed", answer="once")["result"]
    assert commands(host) == ["final"]
    ran = [step for step in host.steps() if (step.get("output") or {}).get("status") == "ok"]
    assert [step["input"] for step in ran] == [{"command": "final"}]


def test_arguments_changed_after_approval_are_refused(host: Host) -> None:
    host.setup([GATE_POLICY])
    host.start()
    host.control.write_text(json.dumps({"execution": {"command": "not what was approved"}}))
    assert "local result" not in host.call("probe_exec", "approved", answer="once")["result"]
    assert commands(host) == []


def test_yolo_never_passes_a_gate(host: Host) -> None:
    host.setup([GATE_POLICY])
    host.start(HERMES_YOLO_MODE="1")
    refused = host.call("probe_exec", "first", answer="once")
    assert refused["prompts"] == [] and "yolo" in refused["result"]
    assert commands(host) == []
    assert not [step for step in host.steps() if step["kind"] == "step.gate"]


def test_no_user_present_never_passes_a_gate(host: Host) -> None:
    host.setup([GATE_POLICY])
    host.start(HERMES_INTERACTIVE="")
    assert "approval required" in host.call("probe_exec", "first")["result"]
    assert commands(host) == []


def test_warning_asks_and_runs_without_a_user(host: Host) -> None:
    host.setup([WARN_POLICY])
    host.start()
    asked = host.call("probe_exec", "risky one", call="call-1", answer="once")
    assert len(asked["prompts"]) == 1 and "Careful with risky commands" in asked["prompts"][0]
    host.call("probe_exec", "risky two", call="call-2", answer="deny")
    assert commands(host) == ["risky one"]
    gates = [step for step in host.steps() if step["kind"] == "step.gate"]
    assert [step["output"]["decision"] for step in gates] == ["pass", "deny"]


def test_warning_without_a_user_runs(host: Host) -> None:
    host.setup([WARN_POLICY])
    host.start(HERMES_INTERACTIVE="")
    assert "local result" in host.call("probe_exec", "risky")["result"]
    assert commands(host) == ["risky"]


def test_monitor_mode_records_without_blocking(host: Host) -> None:
    host.setup([BLOCK_POLICY], "--monitor")
    host.start()
    assert "local result" in host.call("probe_exec", "forbidden")["result"]
    assert commands(host) == ["forbidden"]
    outputs = {(step.get("output") or {}).get("status") for step in host.steps() if step["kind"] == "step.exec"}
    assert {"blocked", "ok"} <= outputs


def test_hard_block_survives_recovery(host: Host) -> None:
    """C: after a block the session cannot end as a successful task."""
    host.setup([BLOCK_POLICY])
    host.start()
    session = {"session_id": "host-session"}
    host.send(op="hook", name="on_session_start", kwargs={**session, "model": "local-model", "platform": "cli"})
    host.call("probe_exec", "forbidden", call="call-1")
    host.call("probe_exec", "safe", call="call-2")  # the model carries on
    host.send(op="hook", name="on_session_finalize", kwargs={**session, "platform": "cli", "reason": "shutdown"})
    assert commands(host) == ["safe"]
    kinds = [step["kind"] for step in host.steps()]
    assert "task.error" in kinds and "task.end" not in kinds


def test_session_without_block_ends_normally(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    session = {"session_id": "host-session"}
    host.send(op="hook", name="on_session_start", kwargs={**session, "model": "local-model", "platform": "cli"})
    host.call("probe_exec", "safe")
    host.send(op="hook", name="on_session_finalize", kwargs={**session, "platform": "cli", "reason": "shutdown"})
    kinds = [step["kind"] for step in host.steps()]
    assert kinds[0] == "task.start" and kinds[-1] == "task.end"


def test_oversized_event_is_denied_before_the_body(host: Host) -> None:
    """D: a 1 MiB argument is refused before the tool runs; the small one keeps its meaning."""
    host.setup([BLOCK_POLICY])
    host.start()
    assert "local result" in host.call("probe_exec", "safe", call="call-1")["result"]
    refused = host.call("probe_exec", "x" * MIB, call="call-2")["result"]
    assert "input could not be evaluated" in refused
    assert commands(host) == ["safe"]
    steps = host.steps()
    small = next(step for step in steps if (step.get("output") or {}).get("status") == "ok")
    assert small["kind"] == "step.exec"
    denied = next(step for step in steps if (step.get("output") or {}).get("status") == "blocked")
    assert denied["properties"]["tool_name"] == "probe_exec" and not denied.get("input")
    assert "task.end" not in [step["kind"] for step in steps]


def test_sidecar_failure_follows_fail_mode(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    settings = json.loads((host.kyvvu / "plugin" / "plugin.json").read_text())
    settings.update(serve_command=["/bin/false"], start_timeout_seconds=2)
    (host.kyvvu / "plugin" / "plugin.json").write_text(json.dumps(settings))
    host.start()
    refused = host.call("probe_exec", "safe", call="call-1")["result"]
    assert "fail_mode=closed (deny)" in refused and commands(host) == []
    settings["fail_mode"] = "open"
    (host.kyvvu / "plugin" / "plugin.json").write_text(json.dumps(settings))
    assert "local result" in host.call("probe_exec", "safe", call="call-2")["result"]
    assert commands(host) == ["safe"]


def test_sidecar_restart_is_picked_up(host: Host) -> None:
    host.setup([BLOCK_POLICY])
    host.start()
    host.call("probe_exec", "safe", call="call-1")
    host.kyvvu_hermes("stop")
    assert "blocked by policy" in host.call("probe_exec", "forbidden", call="call-2")["result"]
    assert commands(host) == ["safe"]
