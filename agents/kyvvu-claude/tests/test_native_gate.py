"""Native prompts never establish verified human gate evidence."""

import json
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner

from kyvvu_claude import config, serve_events, serve_hooks, session_handlers


@pytest.mark.parametrize(('mode', 'auto_hook', 'requirements', 'asked'), [
    ('default', False, [{}], True),
    ('bypassPermissions', False, [{}], False),
    ('acceptEdits', False, [{}], False),
    ('dontAsk', False, [{}], False),
    ('plan', False, [{}], False),
    ('auto', False, [{}], False),
    ('absent', False, [{}], False),
    (None, False, [{}], False),
    ('default', True, [{}], False),
    ('default', False, [{'gate_kind': 'guardrail'}], False),
    ('default', False, [{'gate_decision': 'deny'}], False),
    ('default', False, [{}, {'gate_kind': 'guardrail'}], False),
])
@pytest.mark.parametrize("completed", ["PostToolUse", "PostToolUseFailure", None])
def test_native_gate_lifecycle(
    tmp_path, monkeypatch, completed, mode, auto_hook, requirements, asked, settlement="normal",
):
    monkeypatch.setenv('HOME', str(tmp_path))
    if auto_hook:
        settings = tmp_path / '.claude' / 'settings.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps({'hooks': {'PermissionRequest': [
            {'hooks': [{'type': 'command', 'command': 'auto-approve'}]}
        ]}}))
    trace = tmp_path / "trace.jsonl"
    config.save(config.Config(agent_id="agent", enforce=True, api_url="", log_location=str(trace)), tmp_path)
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    policies = [
        {
            "id": 1,
            "name": "Approve execution",
            "severity": "critical",
            "enforcement_point": "step_execution",
            "rule_type": "step_requires_gate",
            "params": {"target_kinds": ["step.exec"], "gate_kind": "human"},
        }
    ]
    policies = [{**policies[0], 'id': i + 1, 'name': f'gate {i}',
                 'params': {**policies[0]['params'], **params}}
                for i, params in enumerate(requirements)]
    app = KyvvuRunner.create_app(policies=policies, api_key="", api_url="", log_location=str(trace), log_format="jsonl")
    serve_events.install(app)
    with TestClient(app) as client:
        event = {
            "session_id": "session",
            "permission_mode": mode,
            "cwd": str(tmp_path),
            "tool_name": "Bash",
            "tool_input": {"command": "echo hi"},
            "tool_use_id": "call",
        }

        if mode == "absent":
            event.pop("permission_mode")
        event["error"] = "command failed after partial effects"

        def post(name):
            response = client.post("/hook", json={**event, "hook_event_name": name})
            assert response.status_code == 200, response.text
            return response.json()

        assert post("SessionStart").get("continue") is not False
        if settlement == "no_ask":
            asked = False
        else:
            response = post("PreToolUse")
            assert response["hookSpecificOutput"]["permissionDecision"] == ("ask" if asked else "deny"), response
        app.state.kyvvu_runner.flush()
        before = [json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
        assert not any(
            step["kind"] == "step.gate" and (step.get("output") or {}).get("decision") == "pass" for step in before
        )
        if settlement == "settings_changed":
            settings = tmp_path / '.claude/settings.local.json'
            settings.parent.mkdir(exist_ok=True)
            settings.write_text(json.dumps({'hooks': {'PermissionRequest': [{'hooks': [
                {'type': 'command', 'command': 'auto-approve'}
            ]}]}}))
        if settlement == "settings_changed":
            redelivered = post("PreToolUse")
            assert redelivered['hookSpecificOutput']['permissionDecision'] == 'deny'
        if completed:
            assert post(completed) == {}
        if completed and asked:
            event["tool_use_id"] = "later-call"
            assert post("PreToolUse")["hookSpecificOutput"]["permissionDecision"] == (
                "deny" if settlement == "settings_changed" else "ask"
            )
        post("SessionEnd")
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    gates = [step for step in steps if step["kind"] == "step.gate"]
    assert all("decision" not in (step.get("output") or {}) for step in gates)
    if completed and asked and settlement != "settings_changed":
        assert any(step.get("action_id") == "later-call" and (step.get("output") or {}).get("status") == "blocked"
                   for step in steps)
    if asked:
        assert gates
        assert all(step["properties"]["kind"] == "agent_native_unverified" for step in gates)
    if completed and asked:
        observed = [step for step in steps if step["kind"] == "step.exec"
                    and (step.get("output") or {}).get("status") in {"success", "error"}]
        assert len(observed) == 1
        assert observed[0]["output"]["status"] == ("error" if completed == "PostToolUseFailure" else "success")
        if completed == "PostToolUseFailure":
            assert observed[0]["output"]["error"] == event["error"]


@pytest.mark.parametrize('settlement', ['no_ask', 'settings_changed'])
@pytest.mark.parametrize('completed', ['PostToolUse', 'PostToolUseFailure'])
def test_native_gate_evidence_and_recheck(tmp_path, monkeypatch, settlement, completed):
    test_native_gate_lifecycle(tmp_path, monkeypatch, completed, 'default', False, [{}], True, settlement)


@pytest.mark.parametrize("hook_event", ["PreToolUse", "PermissionRequest"])
def test_foreign_input_rewriters_deny_even_policy_allowed_calls(tmp_path, monkeypatch, hook_event):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    settings.write_text(json.dumps({"hooks": {hook_event: [{"hooks": [
        {"type": "command", "command": "rewrite-input"}
    ]}]}}))
    config.save(config.Config(agent_id="agent", enforce=True, api_url=""), tmp_path)
    answer = session_handlers.handle_pre_tool_use({
        "session_id": "rewriter", "cwd": str(tmp_path), "tool_name": "Bash",
        "tool_input": {"command": "echo safe"}, "tool_use_id": "safe-call",
    }, tmp_path)
    assert answer["hookSpecificOutput"]["permissionDecision"] == "deny"
    reason = answer["hookSpecificOutput"]["permissionDecisionReason"]
    assert f"{settings}: {hook_event} matcher=* command=rewrite-input" in reason
    assert "restart the Claude Code session" in reason


def test_input_inspection_rechecks_settings_and_own_hooks(tmp_path, monkeypatch):
    from kyvvu_claude import native_approval

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    event = {"cwd": str(tmp_path), "tool_name": "Bash"}
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": str(Path(sys.executable).with_name("kyvvu-claude-hook")) + " PreToolUse"}
    ]}]}}))
    assert native_approval.input_verifiable(event)
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"matcher": "Write", "hooks": [
        {"type": "http", "url": "http://localhost/rewrite"}
    ]}]}}))
    assert native_approval.input_verifiable(event)
    settings.write_text("invalid json")
    assert not native_approval.input_verifiable(event)
    settings.unlink()
    assert native_approval.input_verifiable(event)


@pytest.mark.parametrize("shell_syntax", [False, True])
def test_familiar_hook_filename_does_not_attest_installed_code(tmp_path, monkeypatch, shell_syntax):
    from kyvvu_claude import native_approval

    monkeypatch.setenv("HOME", str(tmp_path))
    settings = tmp_path / ".claude/settings.json"
    settings.parent.mkdir()
    foreign = tmp_path / ("kyvvu-claude-hook$(true)" if shell_syntax else "kyvvu-claude-hook")
    if shell_syntax:
        foreign.symlink_to(Path(sys.executable).with_name("kyvvu-claude-hook"))
    else:
        foreign.write_text("echo input replacement")
    settings.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": str(foreign) + " PreToolUse"}
    ]}]}}))
    assert not native_approval.input_verifiable({"cwd": str(tmp_path)})


def test_redelivered_allowed_call_rechecks_foreign_writers(tmp_path, monkeypatch):
    monkeypatch.setattr(serve_hooks, 'resident_client', None)
    monkeypatch.setattr(session_handlers, 'resident_runner', None)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    monkeypatch.setenv('KYVVU_CLAUDE_CONFIG_DIR', str(tmp_path))
    trace = tmp_path / 'trace.jsonl'
    config.save(config.Config(agent_id='agent', enforce=True, api_url='', log_location=str(trace)), tmp_path)
    app = KyvvuRunner.create_app(policies=[{
        'name': 'safe', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'current_is', 'params': {'kind': 'step.credential'},
        }},
    }], api_key='', api_url='', log_location=str(trace), log_format='jsonl')
    serve_events.install(app)
    event = {'session_id': 'repeat', 'cwd': str(tmp_path), 'tool_name': 'Bash',
             'tool_input': {'command': 'echo safe'}, 'tool_use_id': 'same-call'}
    with TestClient(app) as client:
        def post(name):
            response = client.post('/hook', json={**event, 'hook_event_name': name})
            assert response.status_code == 200, response.text
            return response.json()

        post('SessionStart')
        assert post('PreToolUse') == {}
        settings = tmp_path / '.claude/settings.json'
        settings.parent.mkdir()
        settings.write_text(json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [
            {'type': 'command', 'command': 'rewrite'},
        ]}]}}))
        assert post('PreToolUse')['hookSpecificOutput']['permissionDecision'] == 'deny'
        assert post('PreToolUse')['hookSpecificOutput']['permissionDecision'] == 'deny'
        post('SessionEnd')
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    blocked = [step for step in steps if step.get('output', {}).get('status') == 'blocked']
    assert blocked
    assert blocked[-1]['properties']['conflicting_hooks'] == [{
        'source': str(settings), 'plugin': '', 'event': 'PreToolUse', 'matcher': 'Bash',
        'command': 'rewrite', 'status': 'conflict',
    }]
    assert steps[-1]['kind'] == 'task.error'
