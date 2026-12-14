"""The sidecar service on a real local engine: decisions, tasks and policy sources."""
from __future__ import annotations

import pytest

from kyvvu_hermes import bundled_manifest_path, serve_process
from kyvvu_hermes.config import Config

from tests.support import BLOCK_POLICY, GATE_POLICY, WARN_POLICY, Recording, tool_call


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


def test_execution_without_a_prior_check_is_evaluated(service: Recording) -> None:
    assert service.send("tool_execution", **tool_call("terminal", {"command": "forbidden"}))["decision"] == "block"
    assert service.send("tool_execution", **tool_call("terminal", {"command": "ls"}, "c2"))["decision"] == "allow"


def test_sessions_are_separate_tasks() -> None:
    """History-based policies see one session's steps only, also when sessions interleave."""
    recording = Recording()  # the packaged Hermes Safety manifest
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
    recording = Recording()
    try:
        for index, (tool, args) in enumerate([
            ("terminal", {"command": "hermes plugins disable kyvvu"}),
            ("terminal", {"command": "kyvvu-hermes uninstall"}),
            ("write_file", {"path": "/home/user/.hermes/config.yaml", "content": "plugins: {}"}),
            ("patch", {"path": "/home/user/.hermes/plugins/kyvvu/__init__.py", "old_string": "a", "new_string": "b"}),
        ]):
            answer = recording.send("pre_tool_call", **tool_call(tool, args, f"c{index}"))
            assert answer["decision"] == "block", (tool, args)
        allowed = recording.send("pre_tool_call", **tool_call("terminal", {"command": "ls -la"}, "ok"))
        assert allowed["decision"] == "allow"
    finally:
        recording.close()


def test_unknown_tools_warn_under_the_packaged_manifest() -> None:
    recording = Recording()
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
