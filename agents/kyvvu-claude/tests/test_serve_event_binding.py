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
