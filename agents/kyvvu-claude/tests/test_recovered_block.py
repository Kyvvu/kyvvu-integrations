"""A session that recovers a hard tool denial cannot export task.end."""
import json
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner
from kyvvu_claude import config, serve_events, serve_hooks, session_handlers


def test_session_end_retains_hard_tool_denial(tmp_path, monkeypatch):
    monkeypatch.setenv('KYVVU_CLAUDE_CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(serve_hooks, 'resident_client', None)
    monkeypatch.setattr(session_handlers, 'resident_runner', None)
    config.save(config.Config(agent_id='agent', agent_key='agent', api_url='', enforce=True), tmp_path)
    trace = tmp_path / 'trace.jsonl'
    app = KyvvuRunner.create_app(api_key='', api_url='', log_location=str(trace), log_format='jsonl', policies=[{
        'name': 'no exec', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'current_is', 'params': {'kind': 'step.exec'},
        }},
    }])
    serve_events.install(app)
    event = {'session_id': 'recovered-session', 'tool_name': 'Bash',
             'tool_input': {'command': 'echo blocked'}, 'tool_use_id': 'call-one'}
    with TestClient(app) as client:
        def post(name):
            response = client.post('/hook', json={**event, 'hook_event_name': name})
            assert response.status_code == 200
            return response.json()
        post('SessionStart')
        assert post('PreToolUse')['hookSpecificOutput']['permissionDecision'] == 'deny'
        post('SessionEnd')
        app.state.kyvvu_runner.flush()
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    assert steps[-1]['kind'] == 'task.error'
    assert not any(step['kind'] == 'task.end' for step in steps)
