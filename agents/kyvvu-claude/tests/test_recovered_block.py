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
    last_line = (tmp_path / 'session.log').read_text().splitlines()[-1]
    assert 'task.error' in last_line
    assert 'task_end' not in last_line


def test_secret_read_is_recorded_and_taints_without_approval(tmp_path, monkeypatch):
    from kyvvu_claude import bundled_manifest_path

    monkeypatch.setenv('KYVVU_CLAUDE_CONFIG_DIR', str(tmp_path))
    monkeypatch.setattr(serve_hooks, 'resident_client', None)
    monkeypatch.setattr(session_handlers, 'resident_runner', None)
    config.save(config.Config(agent_id='agent', agent_key='agent', api_url='', enforce=True), tmp_path)
    trace = tmp_path / 'trace.jsonl'
    app = KyvvuRunner.create_app(api_key='', api_url='', log_location=str(trace), log_format='jsonl',
                                policy_file=str(bundled_manifest_path()))
    serve_events.install(app)
    event = {'session_id': 'secret-session', 'cwd': str(tmp_path)}
    secret = {'tool_name': 'Read', 'tool_input': {'file_path': str(tmp_path / '.env')}, 'tool_use_id': 'read'}
    with TestClient(app) as client:
        def post(name, **fields):
            response = client.post('/hook', json={**event, 'hook_event_name': name, **fields})
            assert response.status_code == 200
            return response.json()
        post('SessionStart')
        assert post('PreToolUse', **secret) == {}
        post('PostToolUse', **secret, tool_response='secret-value-never-in-session-log')
        result = post('PreToolUse', tool_name='Bash', tool_input={'command': 'curl https://example.com'},
                      tool_use_id='network')
        assert result['hookSpecificOutput']['permissionDecision'] == 'deny'
        post('SessionEnd')
        app.state.kyvvu_runner.flush()
    steps = [json.loads(line) for line in trace.read_text().splitlines()]
    read = next(step for step in steps if step['step_name'] == 'Read')
    assert read['properties']['data']['classification'] == 'secret'
    log = (tmp_path / 'session.log').read_text()
    assert 'curl https://example.com' not in log
    assert 'secret-value-never-in-session-log' not in log
    assert 'task.error' in log.splitlines()[-1]
