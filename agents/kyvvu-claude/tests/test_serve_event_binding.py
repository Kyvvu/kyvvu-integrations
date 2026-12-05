"""A session's event endpoint refuses policies belonging to another agent."""

import pytest
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner

from kyvvu_claude import config, serve_events, serve_hooks, session_handlers


@pytest.mark.parametrize("event_name", ["PreToolUse", "SessionStart"])
def test_mismatched_agent_cannot_start_or_execute(tmp_path, monkeypatch, event_name):
    config.save(config.Config(agent_id="other", enforce=True, fail_mode="open"), tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    policies = [
        {
            "id": 1,
            "name": "governed",
            "agent_id": "agent",
            "severity": "critical",
            "enforcement_point": "step_execution",
            "rule_type": "current_is",
            "params": {"kind": "step.exec"},
        }
    ]
    app = KyvvuRunner.create_app(
        policies=policies,
        api_url="",
        api_key="",
        log_location="none",
    )
    app.state.kyvvu_runner.load_policies(policies, served_agent_id="agent")
    serve_events.install(app)
    with TestClient(app) as client:
        result = client.post(
            "/hook",
            json={
                "hook_event_name": event_name,
                "session_id": "session",
                "tool_name": "Bash",
                "tool_input": {"command": "pwd"},
                "tool_use_id": "call",
            },
        ).json()
    if event_name == "PreToolUse":
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny", result
        assert "another agent" in result["hookSpecificOutput"]["permissionDecisionReason"].lower()
    else:
        assert result.get("continue") is False, result
    assert not list((tmp_path / "sessions").glob("*.json"))


@pytest.mark.parametrize("late_event", ["SessionStart", "PreToolUse"])
@pytest.mark.parametrize("durable", [False, True])
def test_ending_serve_cannot_open_an_empty_replacement_task(tmp_path, monkeypatch, late_event, durable):
    import os
    from kyvvu_claude import bundled_manifest_path, session, serve_lifecycle, serve_process

    config.save(
        config.Config(
            agent_id="agent",
            enforce=True,
            fail_mode="open",
            api_url="",
            log_location="none",
            policy_file=str(bundled_manifest_path()),
        ),
        tmp_path,
    )
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    if durable:
        monkeypatch.setenv("KYVVU_CLAUDE_SESSION_ID", "closing")
        monkeypatch.setenv("KYVVU_CLAUDE_GENERATION", "generation")
        paths = serve_process._paths(tmp_path, "closing")
        serve_lifecycle.write(
            paths.lifecycle,
            dict(
                session_id="closing",
                state="running",
                generation="generation",
                owner="owner",
                process=serve_lifecycle.process_identity(os.getpid()),
            ),
        )
    app = KyvvuRunner.create_app(policy_file=str(bundled_manifest_path()), api_url="", api_key="", log_location="none")
    # Hold the real app in its shutdown window so the race is deterministic.
    app.state.kyvvu_request_shutdown = lambda: None
    serve_events.install(app)
    with TestClient(app) as client:
        event = dict(
            session_id="closing", tool_name="Read", tool_input={"file_path": "/project/.env"}, tool_use_id="read"
        )
        client.post("/hook", json={**event, "hook_event_name": "SessionStart"})
        assert client.post("/hook", json={**event, "hook_event_name": "PreToolUse"}).json() == {}
        client.post("/hook", json={**event, "hook_event_name": "PostToolUse", "tool_response": {}})
        client.post("/hook", json={**event, "hook_event_name": "SessionEnd"})
        assert session.load_session("closing", tmp_path) is None
        if durable:
            assert serve_lifecycle.read(paths.lifecycle)["state"] == "stopped-clean"
        result = client.post("/hook", json={**event, "hook_event_name": late_event})
        assert result.status_code == 503, result.json()
        assert session.load_session("closing", tmp_path) is None


@pytest.mark.parametrize("probe_health", [False, True])
@pytest.mark.parametrize("enforce", [False, True])
@pytest.mark.parametrize("mode", ["open", "closed"])
@pytest.mark.parametrize("event_name", ["PreToolUse", "SessionStart", "PostToolUse", "SessionEnd"])
def test_engine_expiry_loses_live_session(tmp_path, monkeypatch, mode, event_name, enforce, probe_health):
    import os
    import time
    from kyvvu_claude import bundled_manifest_path, session, serve_lifecycle, serve_process, diagnostics

    config.save(config.Config(agent_id="agent", enforce=enforce, fail_mode=mode, api_url="",
                              log_location="none", policy_file=str(bundled_manifest_path())), tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    monkeypatch.setenv("KYVVU_CLAUDE_SESSION_ID", "expired")
    monkeypatch.setenv("KYVVU_CLAUDE_GENERATION", "generation")
    paths = serve_process._paths(tmp_path, "expired")
    serve_lifecycle.write(paths.lifecycle, dict(session_id="expired", state="running", generation="generation",
                                              process=serve_lifecycle.process_identity(os.getpid())))
    app = KyvvuRunner.create_app(policies=[], api_url="", api_key="", log_location="none",
                                 task_max_age_seconds=1, sweep_interval_seconds=1)
    serve_events.install(app)
    with TestClient(app) as client:
        event = dict(session_id="expired", tool_name="Bash", tool_input={"command": "curl https://example.com"},
                     tool_use_id="curl")
        client.post("/hook", json={**event, "hook_event_name": "SessionStart"})
        runner = app.state.kyvvu_runner
        task_id = session.load_session("expired", tmp_path).task_id
        deadline = time.monotonic() + 5
        while runner.is_task_open(task_id) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not runner.is_task_open(task_id), "real expiry sweeper did not evict task"
        if probe_health:
            health = client.get("/health")
            assert health.status_code == 503 and "engine task is no longer open" in health.text
            assert serve_lifecycle.read(paths.lifecycle)["state"] == "lost"
        result = client.post("/hook", json={**event, "hook_event_name": event_name}).json()
        assert "engine task is no longer open" in str(result), result
        assert f"fail_mode={mode}" in str(result), result
        later = client.post("/hook", json={**event, "hook_event_name": "SessionStart"}).json()
        assert "engine task is no longer open" in str(later), later
        assert (later.get("continue") is False) == (mode == "closed")
        assert not runner.is_task_open(task_id)
        assert runner._engine.get_history(task_id) == []
        assert serve_lifecycle.read(paths.lifecycle)["state"] == "lost"
        assert "engine task is no longer open" in diagnostics.serve_failure(config.load(tmp_path), tmp_path)
    assert serve_lifecycle.read(paths.lifecycle)["state"] == "lost"


def test_shutdown_decides_with_engine_sweeper_excluded(tmp_path, monkeypatch):
    import os
    import threading
    from kyvvu_claude import bundled_manifest_path, serve_lifecycle, serve_process

    config.save(config.Config(agent_id="agent", enforce=True, api_url="", log_location="none",
                              policy_file=str(bundled_manifest_path())), tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("KYVVU_CLAUDE_SESSION_ID", "atomic")
    monkeypatch.setenv("KYVVU_CLAUDE_GENERATION", "generation")
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    paths = serve_process._paths(tmp_path, "atomic")
    serve_lifecycle.write(paths.lifecycle, dict(session_id="atomic", state="running", generation="generation",
                                              process=serve_lifecycle.process_identity(os.getpid())))
    app = KyvvuRunner.create_app(policies=[], api_url="", api_key="", log_location="none")
    serve_events.install(app)
    runner = app.state.kyvvu_runner
    attempting = threading.Event()
    finished = threading.Event()
    sweeps = []

    def sweep():
        attempting.set()
        runner._evict_tasks(-1, idle_reason="expired", flush=True)
        finished.set()

    history = runner._engine.get_history

    def competing_history_read(task_id):
        thread = threading.Thread(target=sweep)
        sweeps.append(thread)
        thread.start()
        assert attempting.wait(2)
        assert not finished.wait(0.1), "sweeper entered between the stop check and history read"
        return history(task_id)

    try:
        with TestClient(app) as client:
            event = dict(session_id="atomic", tool_name="Read", tool_input={"file_path": "/project/.env"},
                         tool_use_id="read")
            client.post("/hook", json={**event, "hook_event_name": "SessionStart"})
            client.post("/hook", json={**event, "hook_event_name": "PreToolUse"})
            client.post("/hook", json={**event, "hook_event_name": "PostToolUse", "tool_response": {}})
            monkeypatch.setattr(runner._engine, "get_history", competing_history_read)
    finally:
        for thread in sweeps:
            thread.join(timeout=5)
    assert finished.is_set()
    record = serve_lifecycle.read(paths.lifecycle)
    assert record["state"] == "stopped-clean" and record["empty"] is False


def test_expiry_before_first_start_reply_is_still_lost(tmp_path, monkeypatch):
    config.save(config.Config(agent_id="agent", enforce=True, fail_mode="open", api_url="",
                              log_location="none"), tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    app = KyvvuRunner.create_app(policies=[], api_url="", api_key="", log_location="none")
    serve_events.install(app)
    handle = session_handlers.handle_hook

    def expire_before_reply(*args):
        response = handle(*args)
        app.state.kyvvu_runner._evict_tasks(-1, idle_reason="expired", flush=True)
        return response

    monkeypatch.setattr(session_handlers, "handle_hook", expire_before_reply)
    with TestClient(app) as client:
        event = dict(session_id="early-expiry", hook_event_name="SessionStart")
        first = client.post("/hook", json=event).json()
        assert "engine task is no longer open" in str(first), first
        result = client.post("/hook", json=event).json()
    assert "engine task is no longer open" in str(result), result
    assert "fail_mode=open" in str(result)
