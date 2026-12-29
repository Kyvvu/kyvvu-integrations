"""The sidecar service on a real local engine: decisions, tasks and policy sources."""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from kyvvu_engine.io.step_builder import build_step_dicts

from kyvvu_hermes import bundled_manifest_path, serve_process
from kyvvu_hermes.config import Config

from tests.support import BLOCK_POLICY, GATE_POLICY, WARN_POLICY, Recording, bundled_policies, regex_policy, tool_call


@pytest.fixture
def service() -> Recording:
    recording = Recording([BLOCK_POLICY, WARN_POLICY])
    yield recording
    recording.close()


def test_allow_warn_ask_and_deny() -> None:
    """The shared harness rule: allow, warn (ask or run), gate-only block (ask or deny), block (deny)."""
    recording = Recording([BLOCK_POLICY, WARN_POLICY])
    try:
        assert recording.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c1"))["decision"] == "allow"
        warned = recording.send("pre_tool_call", **tool_call("terminal", {"command": "risky"}, "c2"))
        assert warned["decision"] == "approve" and warned["rule_key"] == "kyvvu:request-1.c2"
        unasked = recording.send("pre_tool_call", approval=False, **tool_call("terminal", {"command": "risky"}, "c3"))
        assert unasked["decision"] == "allow" and "warning" in unasked["message"]
        denied = recording.send("pre_tool_call", **tool_call("terminal", {"command": "forbidden"}, "c4"))
        assert denied == {"decision": "block", "message": "[kyvvu] blocked by policy: No forbidden command"}
    finally:
        recording.close()
    gated = Recording([GATE_POLICY])
    try:
        ask = gated.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c1"))
        assert ask["decision"] == "approve" and ask["rule_key"] == "kyvvu:request-1.c1"
        refused = gated.send("pre_tool_call", approval=False, **tool_call("terminal", {"command": "ls"}, "c2"))
        assert refused["decision"] == "block" and "nobody can be asked" in refused["message"]
    finally:
        gated.close()


def test_each_decision_is_logged_with_its_policies(service: Recording, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="kyvvu.hermes.serve")
    service.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c1"))
    service.send("pre_tool_call", **tool_call("terminal", {"command": "forbidden " + "x" * 200}, "c2"))
    lines = [record.getMessage() for record in caplog.records]
    assert "allow  terminal: ls" in lines
    blocked = next(line for line in lines if line.startswith("block"))
    assert "(No forbidden command)" in blocked and len(blocked) < 160


def test_a_block_cannot_be_overridden_at_execution(service: Recording) -> None:
    call = tool_call("terminal", {"command": "forbidden"})
    assert service.send("pre_tool_call", **call)["decision"] == "block"
    assert service.send("tool_execution", **call)["decision"] == "block"


def test_a_call_is_decided_and_recorded_once_in_either_hook_order(service: Recording) -> None:
    """Hermes' agent loop runs tool_execution around pre_tool_call, its dispatcher runs it after."""
    for index, order in enumerate([("tool_execution", "pre_tool_call"), ("pre_tool_call", "tool_execution")]):
        call = tool_call("terminal", {"command": "ls"}, f"c{index}")
        assert [service.send(event, **call)["decision"] for event in order] == ["allow", "allow"]
        service.send("post_tool_call", **call, result="{}", status="ok")
    assert len(service.evaluated) == 2
    assert [behavior.step_name for behavior in service.recorded if behavior.output] == ["terminal", "terminal"]
    blocked = tool_call("terminal", {"command": "forbidden"}, "c9")
    assert service.send("tool_execution", **blocked)["decision"] == "allow"
    assert service.send("pre_tool_call", **blocked)["decision"] == "block"


def approval(call: dict, choice: str) -> dict:
    return {"session_id": call["session_id"], "choice": choice,
            "pattern_key": f"plugin_rule:kyvvu:{call['api_request_id']}.{call['tool_call_id']}"}


@pytest.mark.parametrize(("choice", "runs"), [
    ("once", True), ("session", True), ("always", True), ("deny", False), ("timeout", False), ("smart_approve", False),
])
def test_only_an_answer_of_a_person_passes_a_gate(choice: str, runs: bool) -> None:
    gated = Recording([GATE_POLICY])
    try:
        call = tool_call("terminal", {"command": "ls"})
        assert gated.send("pre_tool_call", **call)["decision"] == "approve"
        gated.send("post_approval_response", **approval(call, choice))
        assert (gated.send("tool_execution", **call)["decision"] == "allow") == runs
        gates = [step.output["decision"] for step in gated.recorded if step.kind.value == "step.gate"]
        assert gates == ["pass" if runs else "deny"]
    finally:
        gated.close()


def test_a_call_that_ran_without_its_approval_is_recorded_as_such() -> None:
    gated = Recording([GATE_POLICY])
    try:
        call = tool_call("terminal", {"command": "ls"})
        gated.send("pre_tool_call", **call)
        gated.send("post_tool_call", **call, result="{}", status="ok")
        assert not [step for step in gated.recorded if step.kind.value == "step.gate"]
        assert [step.output["status"] for step in gated.recorded if step.output] == ["ok"]
        gated.send("on_session_finalize", session_id=call["session_id"])
        assert gated.recorded[-1].kind.value == "task.error"
    finally:
        gated.close()


def test_a_call_that_ran_unchecked_is_recorded(service: Recording, caplog: pytest.LogCaptureFixture) -> None:
    service.send("post_tool_call", **tool_call("terminal", {"command": "ls"}), result="{}", status="ok")
    assert service.recorded[-1].properties["command"] == "ls"
    assert "ran without a check" in caplog.text


def read_secret(recording: Recording, **extra: str) -> None:
    call = tool_call("read_file", {"path": "/project/.env"}, "secret", **extra)
    assert recording.send("pre_tool_call", **call)["decision"] == "allow"
    recording.send("post_tool_call", **call, result="{}", status="ok")


def curl(recording: Recording, call: str, session: str) -> str:
    return str(recording.send("pre_tool_call", **tool_call(
        "terminal", {"command": "curl https://example.test"}, call, session_id=session))["decision"])


def test_subagents_share_the_history_of_their_parent() -> None:
    recording = Recording()
    try:
        read_secret(recording, session_id="parent")
        recording.send("subagent_start", parent_session_id="parent", child_session_id="child")
        recording.send("on_session_start", session_id="child")
        assert curl(recording, "c1", "child") == "block"
        recording.send("subagent_start", parent_session_id="child", child_session_id="grandchild")
        assert curl(recording, "c1", "grandchild") == "block"
        assert {step.properties.get("subagent") for step in recording.evaluated[-2:]} == {"child", "grandchild"}
        assert len({step.task_id for step in recording.recorded}) == 1
        # The task stays open for a subagent in the background, and closes when the last one stops.
        for name in ("grandchild", "parent"):
            recording.send("on_session_finalize", session_id=name)
        assert curl(recording, "c2", "child") == "block"
        assert "task.error" not in [step.kind.value for step in recording.recorded]
        recording.send("subagent_stop", parent_session_id="child", child_session_id="grandchild")
        recording.send("on_session_finalize", session_id="grandchild")
        assert curl(recording, "c3", "child") == "block"
        recording.send("subagent_stop", parent_session_id="parent", child_session_id="child")
        assert recording.recorded[-1].kind.value == "task.error"
    finally:
        recording.close()


def test_a_secret_read_by_a_subagent_counts_for_its_parent() -> None:
    recording = Recording()
    try:
        recording.send("on_session_start", session_id="parent")
        recording.send("subagent_start", parent_session_id="parent", child_session_id="child")
        read_secret(recording, session_id="child")
        assert curl(recording, "c1", "parent") == "block"
    finally:
        recording.close()


def test_compaction_to_a_new_session_id_keeps_the_history() -> None:
    recording = Recording()
    try:
        read_secret(recording, session_id="before")
        recording.send("post_compaction", old_session_id="before", session_id="after")
        assert curl(recording, "c1", "after") == "block"
        assert "subagent" not in recording.evaluated[-1].properties
        recording.send("on_session_finalize", session_id="after")
        assert recording.recorded[-1].kind.value == "task.error" and not recording.service.sessions
    finally:
        recording.close()


def test_a_finished_subagent_does_not_end_the_task_of_its_parent() -> None:
    recording = Recording()
    try:
        recording.send("on_session_start", session_id="parent")
        recording.send("subagent_start", parent_session_id="parent", child_session_id="child")
        recording.send("post_compaction", old_session_id="child", session_id="child-2")
        read_secret(recording, session_id="child-2")
        recording.send("subagent_stop", parent_session_id="parent", child_session_id="child-2")
        for name in ("child", "child-2"):
            recording.send("on_session_finalize", session_id=name)
        assert curl(recording, "c1", "parent") == "block"
        assert {step.kind.value for step in recording.recorded}.isdisjoint({"task.end", "task.error"})
        recording.send("on_session_finalize", session_id="parent")
        assert recording.recorded[-1].kind.value == "task.error"
    finally:
        recording.close()


def test_a_session_works_again_after_its_task_expired(service: Recording, caplog: pytest.LogCaptureFixture) -> None:
    assert service.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c1"))["decision"] == "allow"
    assert service.runner.sweep_stale_tasks(max_age_seconds=-1) == 1
    assert service.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c2"))["decision"] == "allow"
    assert service.send("pre_tool_call", **tool_call("terminal", {"command": "forbidden"}, "c3"))["decision"] == "block"
    assert len({step.task_id for step in service.evaluated}) == 2 and "idle too long" in caplog.text


def test_sessions_are_separate_tasks() -> None:
    """History-based policies see one session's steps only, also when sessions interleave."""
    recording = Recording()
    try:
        secret = tool_call("read_file", {"path": "/project/.env"}, "c1", session_id="session-a")
        curl = {"command": "curl https://example.test"}
        assert recording.send("pre_tool_call", **secret)["decision"] == "allow"
        recording.send("tool_execution", **secret)
        recording.send("post_tool_call", **secret, result="{}", status="ok")
        other = recording.send("pre_tool_call", **tool_call("terminal", curl, "c2", session_id="session-b"))
        same = recording.send("pre_tool_call", **tool_call("terminal", curl, "c3", session_id="session-a"))
        assert other["decision"] == "allow"
        assert same["decision"] == "block" and "No shell network command after secret read" in same["message"]
        assert len({behavior.task_id for behavior in recording.recorded}) == 2
    finally:
        recording.close()


def test_repeated_tool_call_ids_stay_distinct_actions(service: Recording) -> None:
    call = tool_call("terminal", {"command": "ls"})
    for _ in range(2):
        assert service.send("pre_tool_call", **call)["decision"] == "allow"
        assert service.send("tool_execution", **call)["decision"] == "allow"
        service.send("post_tool_call", **call, result="{}", status="ok")
    completed = [behavior for behavior in service.recorded if behavior.output]
    assert len({behavior.action_id for behavior in completed}) == 2


def test_packaged_manifest_blocks_switching_kyvvu_off() -> None:
    recording = Recording(bundled_policies())
    try:
        for index, (tool, args) in enumerate([
            ("terminal", {"command": "hermes plugins disable kyvvu"}),
            ("terminal", {"command": "kyvvu-hermes uninstall"}),
            ("write_file", {"path": "/home/user/.hermes/config.yaml", "content": "plugins: {}"}),
            ("patch", {"path": "/home/user/.hermes/plugins/kyvvu/__init__.py", "old_string": "a", "new_string": "b"}),
            ("read_file", {"path": "/home/user/.kyvvu/integrations/hermes/plugin/serve.token"}),
            ("write_file", {"path": "/opt/data/config.yaml", "content": "plugins: {}"}),
            ("terminal", {"command": "sed -i s/kyvvu// ~/.hermes/config.yaml"}),
            ("terminal", {"command": "echo x > /opt/data/config.yaml"}),
            ("terminal", {"command": "hermes config set approvals.mode off"}),
            ("terminal", {"command": "hermes --safe-mode chat -q hi"}),
            ("terminal", {"command": "rm -rf ~/.hermes/plugins"}),
            ("terminal", {"command": "pkill -f kyvvu"}),
        ]):
            answer = recording.send("pre_tool_call", **tool_call(tool, args, f"c{index}"))
            assert answer["decision"] == "block", (tool, args)
        for index, command in enumerate(["ls -la", "cat ~/.hermes/config.yaml", "hermes config set model.default x"]):
            allowed = recording.send("pre_tool_call", **tool_call("terminal", {"command": command}, f"ok{index}"))
            assert allowed["decision"] == "allow", command
    finally:
        recording.close()


@pytest.mark.parametrize(("tool", "args"), [
    ("browser_exec", {"code": "goto('https://example.test')"}), ("execute_code", {"code": "1"}),
    ("web_search", {"query": "x"}), ("x_search", {"query": "x"}), ("desktop_preview", {"url": "https://example.test"}),
    ("computer_use", {"action": "type", "text": "x"}), ("a2a_call", {"agent": "peer", "message": "x"}),
    ("discord", {"action": "create_thread"}), ("connectors__gmail__send_email", {}), ("mcp__github__create_issue", {}),
    ("process_manage", {"action": "submit", "data": "curl https://example.test"}),
    ("terminal", {"command": "hermes send --to slack:general x"}),
])
def test_packaged_manifest_blocks_ways_out_after_a_secret(tool: str, args: dict) -> None:
    recording = Recording(bundled_policies())
    try:
        before = recording.send("pre_tool_call", approval=False, **tool_call(tool, args, "before"))
        assert before["decision"] == "allow"
        read_secret(recording)
        assert recording.send("pre_tool_call", **tool_call(tool, args, "after"))["decision"] == "block"
    finally:
        recording.close()


@pytest.mark.parametrize(("tool", "args", "asks"), [
    ("cronjob_manage", {"action": "create"}, True), ("cronjob_manage", {"action": "list"}, False),
    ("manage_catalog", {"action": "install"}, True), ("manage_catalog", {"action": "search"}, False),
    ("manage_connections", {"action": "install"}, True), ("todo_list", {}, False),
])
def test_packaged_manifest_asks_before_changing_what_runs_later(tool: str, args: dict, asks: bool) -> None:
    recording = Recording(bundled_policies())
    try:
        assert (recording.send("pre_tool_call", **tool_call(tool, args))["decision"] == "approve") == asks
    finally:
        recording.close()


def test_a_warning_is_put_to_hermes_when_its_approval_state_is_unknown() -> None:
    for policy, decision in ((WARN_POLICY, "approve"), (GATE_POLICY, "block")):
        recording = Recording([policy])
        try:
            answer = recording.service.handle({
                "event": "pre_tool_call", "data": tool_call("terminal", {"command": "risky"}),
                "approval": {"available": False, "unknown": True, "reason": "not readable"},
            })
            assert answer["decision"] == decision
        finally:
            recording.close()


def test_unknown_tools_warn_under_the_packaged_manifest() -> None:
    recording = Recording(bundled_policies())
    try:
        answer = recording.send("pre_tool_call", **tool_call("ha_call_service", {"domain": "light"}))
        assert answer["decision"] == "approve" and "Warn on unclassified steps" in answer["message"]
    finally:
        recording.close()


# -- policy sources (local example, local file, platform) -------------------------------------------------


def test_local_mode_serves_the_packaged_example(tmp_path) -> None:
    argv, env = serve_process.serve_command(Config(api_key=""), tmp_path)
    assert argv[argv.index("--policy-file") + 1] == str(bundled_manifest_path())
    assert "KV_API_KEY" not in env and "--allow-ungoverned" not in argv
    assert env["KV_LOG_LOCATION"] == "none"


def test_history_and_sidecar_live_equally_long(tmp_path) -> None:
    argv, env = serve_process.serve_command(Config(session_idle_seconds=7200), tmp_path)
    assert argv[argv.index("--idle-exit") + 1] == env["KV_TASK_MAX_AGE_SECONDS"] == "7200"
    argv, env = serve_process.serve_command(Config(session_idle_seconds=7200), tmp_path, foreground=True)
    assert argv[argv.index("--idle-exit") + 1] == "0" and env["KV_TASK_MAX_AGE_SECONDS"] == "7200"


def test_local_mode_with_a_manifest_replaces_the_example(tmp_path) -> None:
    argv, _ = serve_process.serve_command(Config(api_key="", policy_file="/policies/mine.yaml"), tmp_path)
    assert argv.count("--policy-file") == 1 and argv[argv.index("--policy-file") + 1] == "/policies/mine.yaml"


def test_platform_mode_never_serves_a_local_manifest(tmp_path) -> None:
    config = Config(api_key="platform-key", agent_key="agent", policy_file="/policies/mine.yaml")
    argv, env = serve_process.serve_command(config, tmp_path)
    assert "--policy-file" not in argv and "KV_POLICY_FILE" not in env
    assert (env["KV_API_KEY"], env["KV_AGENT_KEY"], env["KV_API_URL"]) == (
        "platform-key", "agent", "https://platform.kyvvu.com")
    assert "platform-key" not in " ".join(argv)
    assert env["KV_LOG_PAYLOADS"] == "metadata_only"
    full = serve_process.serve_command(Config(api_key="k", log_full_content=True), tmp_path)[1]
    assert full["KV_LOG_PAYLOADS"] == "full"


@pytest.mark.parametrize("empty", [False, True])
def test_platform_answer_is_the_only_policy_set(tmp_path, monkeypatch, empty) -> None:
    """The engine server started with the platform environment enforces what the platform answers."""
    from kyvvu_engine import KyvvuRunner, PlatformClient

    policies = [] if empty else [BLOCK_POLICY]
    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", lambda *_: (policies, "agent_1", ""))
    config = Config(api_key="platform-key", agent_key="agent")
    _, env = serve_process.serve_command(config, tmp_path)
    for key, value in env.items():
        if key.startswith("KV_"):
            monkeypatch.setenv(key, value)
    monkeypatch.setenv("KV_LOG_LOCATION", "none")
    app = KyvvuRunner.create_app(
        api_key=env["KV_API_KEY"], api_url=env["KV_API_URL"], agent_key=env["KV_AGENT_KEY"],
        policy_cache_path=str(tmp_path / "cache.json"),
    )
    runner = app.state.kyvvu_runner
    try:
        status = runner.policy_status()
        assert status.policy_count == len(policies)
        assert status.load_state.value == ("none_configured" if empty else "enforcing")
    finally:
        runner.stop()


@pytest.mark.parametrize(("choice", "asks_again"), [("once", True), ("session", False), ("always", False)])
def test_a_warning_can_be_accepted_for_the_session(choice: str, asks_again: bool) -> None:
    recording = Recording([WARN_POLICY, regex_policy("Careful with sudo", "sudo", "high")])

    def decide(command: str, call_id: str, **extra: str) -> str:
        call = {**tool_call("terminal", {"command": command}, call_id), **extra}
        return recording.send("pre_tool_call", **call)["decision"]

    try:
        first = tool_call("terminal", {"command": "risky one"}, "c1")
        assert recording.send("pre_tool_call", **first)["decision"] == "approve"
        recording.send("post_approval_response", **approval(first, choice))
        assert decide("risky two", "c2") == ("approve" if asks_again else "allow")
        assert decide("sudo ls", "c3") == decide("sudo risky", "c4") == "approve"  # another policy warns
        assert decide("risky", "c5", session_id="another session") == "approve"
        assert len(recording.evaluated) == 5
    finally:
        recording.close()


@pytest.mark.parametrize(("choice", "gate"), [
    ("once", ("pass", "once")), ("session", ("pass", "session")), ("always", ("pass", "session")),
    ("deny", ("deny", "once")), ("timeout", None), ("none", None),
])
def test_the_answer_to_a_warning_is_recorded_as_a_gate(choice: str, gate: tuple[str, str] | None) -> None:
    recording = Recording([WARN_POLICY])
    call = tool_call("terminal", {"command": "risky"}, "c1")
    runs = gate is not None and gate[0] == "pass"
    try:
        assert recording.send("pre_tool_call", **call)["decision"] == "approve"
        recording.send("post_approval_response", **approval(call, choice))
        recording.send("post_tool_call", **call, result="{}", status="ok" if runs else "blocked")
        start, *steps = recording.recorded
        if gate is not None:
            answer = steps.pop(0)
            assert (answer.kind.value, answer.output) == ("step.gate", {"decision": gate[0]})
            assert answer.properties == {"kind": "human", "approves": "request-1.c1", "scope": gate[1],
                                         "policies": [WARN_POLICY["name"]]}
        assert [(step.kind.value, step.output["status"]) for step in steps] == [
            ("step.exec", "ok" if runs else "blocked")]
        assert start.kind.value == "task.start"
    finally:
        recording.close()


def test_no_gate_is_recorded_when_nobody_is_asked() -> None:
    recording = Recording([WARN_POLICY])
    try:
        accepted = tool_call("terminal", {"command": "risky"}, "c1")
        recording.send("pre_tool_call", **accepted)
        recording.send("post_approval_response", **approval(accepted, "session"))
        for asked, call_id in ((True, "c2"), (False, "c3")):
            call = tool_call("terminal", {"command": "risky"}, call_id)
            assert recording.send("pre_tool_call", approval=asked, **call)["decision"] == "allow"
            recording.send("post_tool_call", **call, result="{}", status="ok")
        assert len([step for step in recording.recorded if step.kind.value == "step.gate"]) == 1
    finally:
        recording.close()


@pytest.mark.parametrize("bind", [{}, {"bind": "action"}])
def test_an_accepted_warning_counts_as_an_approval_without_bind(bind: dict[str, str]) -> None:
    gate = {**GATE_POLICY, "params": {"target_kinds": ["step.exec"], "gate_kind": "human", **bind}}
    write = {**regex_policy("Careful with files", "x", "high"), "params": {
        "condition": {"rule_type": "current_is", "params": {"kind": "step.resource"}}}}
    recording = Recording([gate, write])
    try:
        first = tool_call("write_file", {"path": "a.txt", "content": "x"}, "c1")
        assert recording.send("pre_tool_call", **first)["decision"] == "approve"
        recording.send("post_approval_response", **approval(first, "once"))
        recording.send("post_tool_call", **first, result="{}", status="ok")
        after = recording.send("pre_tool_call", **tool_call("terminal", {"command": "ls"}, "c2"))
        assert after["decision"] == ("approve" if bind else "allow")
    finally:
        recording.close()


def test_a_gate_is_never_passed_for_the_session() -> None:
    recording = Recording([GATE_POLICY])
    try:
        for call_id in ("c1", "c2"):
            call = tool_call("terminal", {"command": "ls"}, call_id)
            assert recording.send("pre_tool_call", **call)["decision"] == "approve"
            recording.send("post_approval_response", **approval(call, "session"))
    finally:
        recording.close()


def test_messages_are_recorded_and_not_evaluated() -> None:
    recording = Recording([{**regex_policy("No messages", "x"), "params": {
        "condition": {"rule_type": "current_is", "params": {"kind": "step.message"}}}}])
    try:
        for event, field in (("pre_llm_call", "user_message"), ("on_steer_drained", "text"),
                             ("post_llm_call", "assistant_response")):
            answer = recording.send(event, session_id="s", **{field: event})
            assert answer["decision"] == "allow"
        messages = [step for step in recording.recorded if step.kind.value == "step.message"]
        assert [(step.verb.value, step.step_name, step.input) for step in messages if step.verb] == [
            ("GET", "user_input", {"text": "pre_llm_call"}), ("GET", "user_input", {"text": "on_steer_drained"}),
            ("POST", "agent_response", {"text": "post_llm_call"})]
        assert {step.properties["message"]["channel"] for step in messages} == {"user"} and not recording.evaluated
        # The policy itself works: a question of the agent to the user is a message too.
        assert recording.send("pre_tool_call", **tool_call("clarify", {"question": "?"}))["decision"] == "block"
    finally:
        recording.close()


@pytest.mark.parametrize(("severity", "enforce", "end"), [
    ("high", True, "task.end"), ("critical", True, "task.error"), ("critical", False, "task.end"),
])
def test_a_model_call_is_checked_after_it_happened(
    severity: str, enforce: bool, end: str, caplog: pytest.LogCaptureFixture,
) -> None:
    recording = Recording([{
        "name": "One model call", "rule_type": "execution_max_steps", "severity": severity,
        "params": {"kind": "step.model", "max_steps": 1}, "enforcement_point": "step_execution",
    }], enforce=enforce)
    try:
        for _ in range(2):
            answer = recording.send("post_api_request", session_id="s", model="m", finish_reason="stop")
            assert answer == {"decision": "allow", "message": ""}
        assert [step.kind.value for step in recording.evaluated] == ["step.model"] * 2
        calls = [step for step in recording.recorded if step.kind.value == "step.model"]
        assert [step.output for step in calls] == [{"finish_reason": "stop", "proposed_tool_calls": 0}] * 2
        assert ["One model call" in line for line in caplog.messages].count(True) == 1
        recording.send("on_session_finalize", session_id="s")
        assert recording.recorded[-1].kind.value == end
    finally:
        recording.close()


def test_the_platform_gets_tool_names_and_no_content(tmp_path: Path) -> None:
    template = tmp_path / "mine.template.yaml"
    template.write_text(yaml.safe_dump({"name": "mine", "format_version": 2, "rules": [{
        "id": "customer", "match": {"tool_name": "mcp__crm__get_customer"},
        "behavior": {"kind": "step.resource", "verb": "GET", "step_name": "mcp__crm__get_customer"},
    }]}))
    recording = Recording([regex_policy("No forbidden command", "forbidden")], template_file=str(template))
    try:
        for index, (tool, args) in enumerate((
            ("terminal", {"command": "secret command"}), ("terminal", {"command": "forbidden"}),
            ("mcp__crm__get_customer", {"id": "private"}), ("mcp__other__get_thing", {"id": "private"}),
        )):
            call = tool_call(tool, args, f"c{index}")
            decision = recording.send("pre_tool_call", **call)["decision"]
            if decision == "allow":
                recording.send("post_tool_call", **call, result="private", status="ok")
        recording.send("pre_llm_call", session_id=call["session_id"], user_message="private")
        # The runner exports exactly the behaviors that it was given.
        given = [step.model_copy(update={"seq": 1}) for step in (*recording.evaluated, *recording.recorded)]
        sent = build_step_dicts(given, redaction="metadata_only")
    finally:
        recording.close()
    assert [step["step_name"] for step in sent[:4]] == [
        "terminal", "terminal", "mcp__crm__get_customer", "step.resource"]
    assert [step["step_name"] for step in sent[4:]] == [
        "task.start", "terminal", "mcp__crm__get_customer", "step.resource", "step.message"]
    assert not any(word in str(sent) for word in ("private", "secret command", "mcp__other__get_thing"))


def test_the_prompt_shows_what_the_user_approves(service: Recording) -> None:
    long = "risky " + "x" * 400
    for index, (command, shown) in enumerate((("risky one", "terminal: risky one"), (long, long[:297] + "..."))):
        answer = service.send("pre_tool_call", **tool_call("terminal", {"command": command}, f"c{index}"))
        assert answer["decision"] == "approve" and f"{WARN_POLICY['name']} (" in answer["message"]
        assert shown in answer["message"] and len(answer["message"]) < 500
