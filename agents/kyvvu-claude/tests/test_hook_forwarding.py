"""Hook subprocesses forward events without owning a runner or task state."""

import json
from unittest.mock import Mock, patch

import pytest

from kyvvu_claude import config, hooks
from kyvvu_claude.serve_process import StartRefused


@pytest.mark.parametrize("name", ["SessionStart", "PreToolUse", "PostToolUse", "SessionEnd"])
def test_forwards_event_without_task_state(tmp_path, name):
    cfg = config.Config(agent_id="agent", agent_key="agent", enforce=True)
    config.save(cfg, tmp_path)
    event = {"hook_event_name": name, "session_id": "session", "tool_name": "Bash"}
    client = Mock()
    client.hook.return_value = {"hookSpecificOutput": {"permissionDecision": "ask"}}
    method = "ensure_started" if name == "SessionStart" else "reuse"
    with patch(f"kyvvu_claude.serve_process.{method}", return_value=client) as start:
        assert hooks.handle_hook(json.dumps(event), tmp_path) == client.hook.return_value
    start.assert_called_once()
    client.hook.assert_called_once()
    assert client.hook.call_args.args == (event,)
    assert 0 < client.hook.call_args.kwargs['timeout'] <= hooks.HOOK_TIMEOUTS[name] * hooks.HOOK_WORK_FRACTION
    assert not (tmp_path / "sessions").exists()


@pytest.mark.parametrize(("mode", "expected"), [("open", "allow"), ("closed", "deny")])
def test_missing_sidecar_start_failure_uses_fail_mode(tmp_path, mode, expected):
    config.save(config.Config(agent_id="agent", fail_mode=mode), tmp_path)
    with patch("kyvvu_claude.serve_process.reuse", side_effect=StartRefused("unavailable")):
        response = hooks.handle_hook(json.dumps({"hook_event_name": "PreToolUse", "session_id": "session"}), tmp_path)
    assert response.get("hookSpecificOutput", {}).get("permissionDecision", "allow") == expected
    assert not (tmp_path / "sessions").exists()


@pytest.mark.parametrize("raw", ["[]", "null", "true", "{bad"])
def test_invalid_events_still_return_json(raw, tmp_path):
    assert hooks.handle_hook(raw, tmp_path) == {}


def test_unexpected_failure_still_returns_a_protocol_decision(tmp_path):
    config.save(config.Config(agent_id="agent", fail_mode="closed"), tmp_path)
    with patch("kyvvu_claude.serve_process.reuse", side_effect=RuntimeError("spawn failed")):
        response = hooks.handle_hook(json.dumps({"hook_event_name": "PreToolUse", "session_id": "session"}), tmp_path)
    assert response["hookSpecificOutput"]["permissionDecision"] == "deny"


@pytest.mark.parametrize('mode', ['open', 'closed'])
def test_sidecar_failure_output_names_the_applied_mode(tmp_path, mode):
    config.save(config.Config(agent_id='agent', fail_mode=mode), tmp_path)
    event = {'hook_event_name': 'PreToolUse', 'session_id': 'session'}
    with patch('kyvvu_claude.serve_process.reuse', side_effect=StartRefused('unavailable')):
        response = hooks.handle_hook(json.dumps(event), tmp_path)
    assert f'fail_mode={mode}' in json.dumps(response)
    if mode == 'open':
        # Defer to Claude's existing permission checks while showing the fallback.
        assert 'allow' in response['systemMessage']
        assert 'hookSpecificOutput' not in response
    else:
        assert response['hookSpecificOutput']['permissionDecision'] == 'deny'
