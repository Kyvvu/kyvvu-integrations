"""Durable session stop facts and identity, through the real hook/serve path."""

import json
import os
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch

import pytest

from kyvvu_claude import config, hooks, serve_process, session_handlers
from tests._manifest import TEST_MANIFEST


@pytest.fixture
def installed(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_RUNTIME_DIR", tempfile.gettempdir())
    config.save(
        config.Config(
            agent_id="agent",
            api_url="",
            policy_file=str(TEST_MANIFEST),
            enforce=True,
            fail_mode="closed",
            log_location="none",
            serve_idle_exit_seconds=2,
        ),
        tmp_path,
    )

    def hook(name, **fields):
        return hooks.handle_hook(json.dumps(dict(hook_event_name=name, session_id="durable", **fields)), tmp_path)

    return hook


@pytest.mark.parametrize("mode", ["open", "closed"])
@pytest.mark.parametrize("source", ["startup", "resume", "compact", "clear", "duplicate"])
def test_idle_stop_with_history_ends_governance(installed, tmp_path, mode, source):
    hook = installed
    hook("SessionStart")
    read = dict(tool_name="Read", tool_input={"file_path": "/project/.env"}, tool_use_id="read")
    assert hook("PreToolUse", **read) == {}
    hook("PostToolUse", **read, tool_response={"secret": "never-checkpoint-this"})
    paths = serve_process._paths(tmp_path, "durable")
    pid = int(paths.pid.read_text())
    deadline = time.monotonic() + 10
    while serve_process._pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not serve_process._pid_alive(pid)
    record = json.loads(paths.lifecycle.read_text())
    assert record["state"] == "stopped-clean" and record["empty"] is False
    assert not list(paths.lifecycle.parent.glob("*.history.json"))
    cfg = config.load(tmp_path)
    cfg.fail_mode = mode
    config.save(cfg, tmp_path)
    with patch.object(serve_process, "_spawn") as spawn:
        response = hook("SessionStart", source=source)
        assert (response.get("continue") is False) == (mode == "closed"), response
        result = hook("PreToolUse", tool_name="Bash", tool_input={"command": "curl https://example.com"},
                      tool_use_id="curl")
        assert result.get("hookSpecificOutput", {}).get("permissionDecision") == ("deny" if mode == "closed" else None)
        assert "governance ended for session durable" in json.dumps(result)
        assert "start a new Claude session" in json.dumps(result)
        spawn.assert_not_called()
    from kyvvu_claude import diagnostics

    assert "governance ended for session durable" in diagnostics.serve_failure(cfg, tmp_path)


@pytest.mark.parametrize("ended", [False, True])
def test_clean_empty_stop_can_restart(installed, tmp_path, ended):
    installed("SessionStart")
    if ended:
        installed("SessionEnd")
    paths = serve_process._paths(tmp_path, "durable")
    pid = int(paths.pid.read_text()) if paths.pid.exists() else None
    deadline = time.monotonic() + 10
    while pid and serve_process._pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert json.loads(paths.lifecycle.read_text())["empty"] is True
    with patch.object(serve_process, "_spawn", wraps=serve_process._spawn) as spawn:
        response = installed("SessionStart", source="resume")
    assert response.get("continue") is not False, response
    assert spawn.call_count == 1
    assert installed("PreToolUse", tool_name="Bash", tool_input={"command": "pwd"}, tool_use_id="pwd") == {}


@pytest.mark.parametrize("mode", ["open", "closed"])
def test_session_end_with_history_cannot_restart(installed, tmp_path, monkeypatch, mode):
    installed("SessionStart")
    read = dict(tool_name="Read", tool_input={"file_path": "/project/.env"}, tool_use_id="read")
    assert installed("PreToolUse", **read) == {}
    installed("PostToolUse", **read, tool_response={"secret": "test-secret"})
    curl = dict(tool_name="Bash", tool_input={"command": "curl https://example.com"})
    denied = installed("PreToolUse", **curl, tool_use_id="before-end")
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    installed("SessionEnd")
    from kyvvu_claude import cli, plugin
    from typer.testing import CliRunner

    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(cli, "_uninstalled_hook_events", lambda: [])
    monkeypatch.setattr(plugin, "_uninstalled_hook_events", lambda: [])

    def assert_healthy():
        status = CliRunner().invoke(cli.app, ["status"])
        assert status.exit_code == 0, status.output
        assert "stopped-clean" in status.output
        assert plugin.doctor()["status"] == "info"
        assert "FAIL" not in plugin.status()

    assert_healthy()
    cfg = config.load(tmp_path)
    cfg.fail_mode = mode
    config.save(cfg, tmp_path)
    with patch.object(serve_process, "_spawn") as spawn:
        response = installed("SessionStart", source="resume")
        spawn.assert_not_called()
        assert (response.get("continue") is False) == (mode == "closed"), response
        result = installed("PreToolUse", **curl, tool_use_id="after-end")
        assert result.get("hookSpecificOutput", {}).get("permissionDecision") == ("deny" if mode == "closed" else None)
        assert "governance ended for session durable" in json.dumps(result)
        assert "start a new Claude session" in json.dumps(result)
        spawn.assert_not_called()

    # Refusing a resume must not turn a completed session into a diagnostic failure.
    assert_healthy()
    started = hooks.handle_hook(json.dumps(dict(hook_event_name="SessionStart", session_id="fresh")), tmp_path)
    assert started.get("continue") is not False, started
    denied = hooks.handle_hook(json.dumps(dict(hook_event_name="PreToolUse", session_id="fresh",
                                              tool_name="Bash", tool_input={"command": "rm -rf /"},
                                              tool_use_id="delete")), tmp_path)
    assert denied["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert_healthy()


def test_concurrent_starts_share_one_generation(installed, tmp_path):
    with patch.object(serve_process, "_spawn", wraps=serve_process._spawn) as spawn:
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(lambda _: installed("SessionStart"), range(4)))
        assert all(r.get("continue") is not False for r in responses), responses
        assert spawn.call_count == 1


@pytest.mark.parametrize("enforce", [False, True])
@pytest.mark.parametrize("mode", ["open", "closed"])
def test_handler_exception_is_no_verdict(tmp_path, monkeypatch, enforce, mode):
    config.save(config.Config(agent_id="agent", enforce=enforce, fail_mode=mode), tmp_path)
    monkeypatch.setattr(
        session_handlers, "handle_pre_tool_use", lambda *args: (_ for _ in ()).throw(RuntimeError("injected"))
    )
    response = session_handlers.handle_hook(
        json.dumps(dict(hook_event_name="PreToolUse", session_id="exception")), tmp_path
    )
    assert response.get("hookSpecificOutput", {}).get("permissionDecision") == ("deny" if enforce else None)
    assert "no verdict" in json.dumps(response)


def test_identity_mismatch_is_never_signalled(tmp_path, monkeypatch):
    from kyvvu_claude import serve_lifecycle as lifecycle

    identity = lifecycle.process_identity(os.getpid())
    assert identity is not None
    wrong = {**identity, "start": "another-process"}
    with patch("os.kill") as kill:
        serve_process._terminate(os.getpid(), wrong)
    kill.assert_not_called()


def test_stale_claimant_cannot_remove_new_generation(tmp_path):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "owner")
    lifecycle.write(paths.lifecycle, dict(session_id="owner", generation="new", owner="new-owner", state="starting"))
    lifecycle.write(paths.claim, dict(generation="new", owner="new-owner"))
    serve_process._release_claim(paths, "old", "old-owner")
    serve_process._remove_files(paths, "old", "old-owner")
    assert json.loads(paths.claim.read_text())["generation"] == "new"
    with patch.object(serve_process, "_spawn") as spawn:
        with pytest.raises(serve_process.StartRefused, match="ownership"):
            serve_process._spawn_and_await("owner", config.Config(), tmp_path, "old", "old-owner")
    spawn.assert_not_called()
    assert json.loads(paths.claim.read_text())["generation"] == "new"


@pytest.mark.parametrize("state", ["running", "starting"])
def test_reboot_marks_generation_lost_without_signalling(tmp_path, state):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "rebooted")
    identity = lifecycle.process_identity(os.getpid())
    lifecycle.write(
        paths.lifecycle,
        dict(
            session_id="rebooted",
            state=state,
            generation="old-boot",
            process={**identity, "boot": "previous-boot"},
            claimant=None,
        ),
    )
    with patch("os.kill") as kill, patch.object(serve_process, "_spawn") as spawn:
        with pytest.raises(serve_process.StartRefused, match="lost"):
            serve_process.ensure_started("rebooted", config.Config(), tmp_path)
    kill.assert_not_called()
    spawn.assert_not_called()
    assert json.loads(paths.lifecycle.read_text())["lost_at"]


def test_live_claimant_is_not_replaced_on_age(tmp_path, monkeypatch):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "slow-owner")
    lifecycle.write(
        paths.lifecycle,
        dict(
            session_id="slow-owner",
            state="starting",
            generation="slow",
            owner="owner",
            process=None,
            claimant=lifecycle.process_identity(os.getpid()),
        ),
    )
    lifecycle.write(paths.claim, dict(generation="slow", owner="owner"))
    monkeypatch.setattr(serve_process, "_CLAIM_WAIT_SECONDS", 0.01)
    with patch.object(serve_process, "_spawn") as spawn:
        with pytest.raises(serve_process.StartRefused, match="starting"):
            serve_process.ensure_started("slow-owner", config.Config(), tmp_path)
    spawn.assert_not_called()
    assert json.loads(paths.claim.read_text()) == dict(generation="slow", owner="owner")


def test_clean_generation_must_finish_exiting_before_replacement(tmp_path, monkeypatch):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "finishing")
    lifecycle.write(
        paths.lifecycle,
        dict(
            session_id="finishing",
            state="stopped-clean",
            empty=True,
            generation="old",
            owner="old-owner",
            process=lifecycle.process_identity(os.getpid()),
        ),
    )
    monkeypatch.setattr(serve_process, "_CLAIM_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(serve_process, "_spawn_probe", lambda cfg: None)
    monkeypatch.setattr(serve_process, "_await_readiness", lambda *args: None)
    with patch.object(serve_process, "_spawn", return_value=os.getpid()) as spawn:
        with pytest.raises(serve_process.StartRefused):
            serve_process.ensure_started("finishing", config.Config(), tmp_path)
    spawn.assert_not_called()
    assert json.loads(paths.lifecycle.read_text())["generation"] == "old"


def test_spawn_without_verifiable_identity_cannot_become_running(tmp_path, monkeypatch):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "unverified")
    lifecycle.write(
        paths.lifecycle,
        dict(
            session_id="unverified",
            state="starting",
            generation="new",
            owner="owner",
            process=None,
            claimant=lifecycle.process_identity(os.getpid()),
        ),
    )
    lifecycle.write(paths.claim, dict(generation="new", owner="owner"))
    monkeypatch.setattr(serve_process, "_spawn", lambda *args: os.getpid())
    monkeypatch.setattr(serve_process, "_await_readiness", lambda *args: None)
    monkeypatch.setattr(lifecycle, "process_identity", lambda pid: None)
    with patch("os.kill") as kill:
        with pytest.raises(serve_process.StartRefused, match="identity"):
            serve_process._spawn_and_await("unverified", config.Config(), tmp_path, "new", "owner")
    kill.assert_not_called()
    assert json.loads(paths.lifecycle.read_text())["state"] == "lost"


@pytest.mark.parametrize("stop_kind", ["SIGTERM", "stop"])
def test_clean_stop_with_pending_intent_cannot_restart(installed, tmp_path, stop_kind):
    installed("SessionStart")
    installed("PreToolUse", tool_name="Read", tool_input={"file_path": "/project/.env"}, tool_use_id="pending")
    paths = serve_process._paths(tmp_path, "durable")
    pid = int(paths.pid.read_text())
    if stop_kind == "SIGTERM":
        serve_process._terminate(pid, serve_process.lifecycle.process_identity(pid))
    else:
        serve_process.stop("durable", tmp_path, task_id=None, agent_id="agent")
    deadline = time.monotonic() + 10
    while serve_process._pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert json.loads(paths.lifecycle.read_text())["empty"] is False
    with patch.object(serve_process, "_spawn") as spawn:
        assert "governance ended" in json.dumps(installed("SessionStart", source="resume"))
    spawn.assert_not_called()


@pytest.mark.parametrize("state,generation", [("lost", "new"), ("running", "old")])
def test_shutdown_cannot_revive_lost_or_certify_another_generation(tmp_path, state, generation):
    from kyvvu_claude import serve_lifecycle as lifecycle

    paths = serve_process._paths(tmp_path, "guard")
    record = dict(session_id="guard", state=state, generation=generation)
    lifecycle.write(paths.lifecycle, record)
    lifecycle.mark_stopped_clean(paths, "new", empty=True)
    assert lifecycle.read(paths.lifecycle) == record
