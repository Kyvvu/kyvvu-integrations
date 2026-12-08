"""A broken serve must be visible at the hook, diagnostics and example boundaries."""
import importlib.util
import json
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest
from fastapi.responses import PlainTextResponse
from kyvvu_engine import KyvvuRunner
from typer.testing import CliRunner

from kyvvu_claude import cli, config, hooks, plugin, serve_client, serve_process, session


@pytest.mark.parametrize("error", [serve_client.ServeFailed(500, "Internal Server Error"),
                                       serve_client.ServeRejected(401), RuntimeError("broken middleware")])
def test_fail_open_names_http_failure(tmp_path, monkeypatch, error):
    config.save(config.Config(agent_id='agent', fail_mode='open'), tmp_path)
    client = Mock()
    client.health.side_effect = error
    monkeypatch.setattr(serve_process, '_client', lambda paths: client)
    monkeypatch.setattr(serve_process, 'reuse', lambda *args: (
        serve_process._await_readiness(serve_process._paths(tmp_path, 'session'), 0.01)
    ))
    response = hooks.handle_hook(json.dumps({'session_id': 'session', 'hook_event_name': 'PreToolUse'}), tmp_path)
    assert str(error) in response['systemMessage']
    assert 'did not answer within' not in response['systemMessage']


@pytest.mark.parametrize('command', ['status', 'doctor', 'plugin-status'])
def test_diagnostics_request_app_and_fail_on_500(tmp_path, monkeypatch, command):
    monkeypatch.setattr(config, 'CONFIG_DIR', tmp_path)
    monkeypatch.setattr(config, 'CONFIG_FILE', tmp_path / 'config.json')
    config.save(config.Config(agent_id='agent', api_url='', policy_file=''))
    monkeypatch.setattr(cli, '_uninstalled_hook_events', lambda: [])
    monkeypatch.setattr(plugin, '_uninstalled_hook_events', lambda: [])
    create = KyvvuRunner.create_app
    requests = []

    def broken_app(**kwargs):
        app = create(**kwargs)

        @app.middleware('http')
        async def broken(request, call_next):
            requests.append(request.url.path)
            return PlainTextResponse('Internal Server Error', status_code=500)

        return app

    monkeypatch.setattr(KyvvuRunner, 'create_app', broken_app)
    if command == 'doctor':
        result = plugin.doctor()
        assert result['status'] == 'fail', result
        output = result['detail']
    elif command == 'plugin-status':
        output = plugin.status()
        assert 'FAIL' in output
    else:
        result = CliRunner().invoke(cli.app, ['status'])
        assert result.exit_code == 1, result.output
        output = result.output
    assert '500' in output
    assert requests == ['/health']


@pytest.mark.parametrize("command", ["status", "doctor", "plugin-status"])
def test_legacy_session_without_lifecycle_is_not_governed(tmp_path, monkeypatch, command):
    monkeypatch.setattr(config, 'CONFIG_DIR', tmp_path)
    monkeypatch.setattr(config, 'CONFIG_FILE', tmp_path / 'config.json')
    config.save(config.Config(agent_id='agent'))
    session.create_session('existing', config_dir=tmp_path)
    monkeypatch.setattr(plugin, '_uninstalled_hook_events', lambda: [])
    client = Mock()
    monkeypatch.setattr(serve_process, '_client', lambda paths: client)
    monkeypatch.setattr(cli, '_uninstalled_hook_events', lambda: [])
    response = hooks.handle_hook(json.dumps(dict(hook_event_name='PreToolUse', session_id='existing')), tmp_path)
    assert 'not running' in json.dumps(response)
    if command == 'doctor':
        result = plugin.doctor()
        assert result['status'] == 'fail', result
        output = result['detail']
    elif command == 'plugin-status':
        output = plugin.status()
        assert 'FAIL' in output
    else:
        result = CliRunner().invoke(cli.app, ['status'])
        assert result.exit_code == 1, result.output
        output = result.output
    assert 'not governed (no verified serve lifecycle record)' in ' '.join(output.split())
    client.health.assert_not_called()


def test_offline_example_reports_start_failure_before_tool_block(monkeypatch, capsys):
    path = Path(__file__).parents[1] / 'examples/offline.py'
    spec = importlib.util.spec_from_file_location('offline', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    events = []

    def failed_hook(argv, *, input, **kwargs):
        event = json.loads(input)
        events.append(event['hook_event_name'])
        return CompletedProcess(argv, 0, json.dumps({
            'continue': False, 'stopReason': '[kyvvu] kyvvu-serve failed with HTTP 500',
        }), '')

    monkeypatch.setattr(module.subprocess, 'run', failed_hook)
    with pytest.raises(RuntimeError, match='kyvvu-serve.*HTTP 500'):
        module.run()
    assert 'PreToolUse' not in events
    assert 'BLOCKED: ls -la' not in capsys.readouterr().out


def test_diagnostics_preserve_platform_transport_boundary():
    from kyvvu_integration_tests.architecture import check_platform_boundary

    check_platform_boundary(Path(__file__).parents[1] / 'kyvvu_claude')


@pytest.mark.parametrize("state", ["running", "starting", "lost"])
def test_dead_generation_remains_failure_even_after_session_end(tmp_path, state):
    from kyvvu_claude import diagnostics, serve_lifecycle

    paths = serve_process._paths(tmp_path, "dead")
    serve_lifecycle.write(paths.lifecycle, dict(session_id="dead", generation="dead-generation",
                                               state=state, process=None, claimant=None, session_ended=True))
    failure = diagnostics.serve_failure(config.Config(), tmp_path)
    assert "lost" in failure and "session dead" in failure
