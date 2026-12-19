"""ACS hands every step to the engine and uses the new agent privacy default."""
from uuid import uuid4

import pytest
from conformance.trace_privacy import MARKER, TracePlatform
from fastapi.testclient import TestClient
from kyvvu_acs.cli import build_guardian
from kyvvu_acs.settings import Settings
from tests._support import make_request, post, user_message


@pytest.mark.parametrize('full', [False, True])
def test_acs_trace_privacy(monkeypatch, tmp_path, full):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, full)
        settings = Settings(api_url=platform.url, api_key='KvKey-privacy-test', agent_key='privacy-test',
                            allow_unsigned=True, log_root=tmp_path / 'logs')
        app = build_guardian(settings)
        with TestClient(app) as client:
            session_id = str(uuid4())
            events = [('steps/userMessage', user_message(MARKER)), ('steps/sessionEnd', {'reason': 'completed'})]
            for method, payload in events:
                result = post(client, make_request(method, payload, session_id=session_id))
                assert 'result' in result, result
        platform.assert_trace(full=full, kinds=['task.start', 'step.message', 'task.end'])


@pytest.mark.parametrize('setting', ['full', 'metadata_only'])
def test_acs_retains_registration_setting(monkeypatch, tmp_path, setting):
    from kyvvu_acs.cli import _build_runner
    from kyvvu_engine import Behavior

    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        platform.log_payloads = setting
        platform.include_policy_privacy = False
        settings = Settings(api_url=platform.url, api_key='KvKey-privacy-test', agent_key='privacy-test')
        runner, agent_id = _build_runner(settings)
        try:
            runner.record(Behavior(agent_id=agent_id, task_id='acs-registration', kind='task.start',
                                   step_name='task.start'))
            runner.record(Behavior(agent_id=agent_id, task_id='acs-registration', kind='step.model', step_name='model',
                                   action_id='action', input={'prompt': MARKER}, output={'text': MARKER}))
            runner.end_task('acs-registration')
            assert runner.flush()
            platform.assert_trace(full=setting == 'full', kinds=['task.start', 'step.model'], evaluated=False)
        finally:
            runner.stop()


def test_acs_command_is_private(monkeypatch, tmp_path):
    import json
    from tests._support import tool_call_request, tool_call_result

    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        settings = Settings(api_url=platform.url, api_key='KvKey-privacy-test', agent_key='privacy-test',
                            allow_unsigned=True, log_root=tmp_path / 'logs')
        app = build_guardian(settings)
        with TestClient(app) as client:
            session_id = str(uuid4())
            request_id = str(uuid4())
            events = [
                ('steps/toolCallRequest', tool_call_request('echo ' + MARKER), request_id),
                ('steps/toolCallResult',
                 tool_call_result('echo ' + MARKER, request_id_ref=request_id, output=MARKER), str(uuid4())),
                ('steps/sessionEnd', {'reason': 'completed'}, str(uuid4())),
            ]
            for method, payload, event_id in events:
                result = post(client, make_request(method, payload, session_id=session_id, request_id=event_id))
                assert 'result' in result, result
        assert platform.batches
        assert MARKER not in json.dumps(platform.batches)
        assert any(step['kind'].startswith('step.') for batch in platform.batches for step in batch['steps'])
        assert any(step['step_name'] == 'bash'
                   for batch in platform.batches for step in batch['steps'])
        assert any(step['properties'].get('tool_name') == 'bash'
                   for batch in platform.batches for step in batch['steps'])


def test_acs_mcp_input_server_and_tool_identity_are_private(monkeypatch, tmp_path):
    import json

    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        settings = Settings(api_url=platform.url, api_key='KvKey-privacy-test', agent_key='privacy-test',
                            allow_unsigned=True, log_root=tmp_path / 'logs')
        app = build_guardian(settings)
        with TestClient(app) as client:
            session_id = str(uuid4())
            for method, payload in [
                ('protocols/MCP/tools/call', {'method': 'tools/call', 'tool': {'name': MARKER},
                                             'server': 'https://example.com/' + MARKER}),
                ('steps/sessionEnd', {'reason': 'completed'}),
            ]:
                result = post(client, make_request(method, payload, session_id=session_id))
                assert 'result' in result, result
        assert platform.batches
        assert MARKER not in json.dumps(platform.batches)
        resource = next(step for batch in platform.batches for step in batch['steps']
                        if step['kind'] == 'step.resource')
        assert resource['step_name'] == 'step.resource'
        assert resource['properties']['target'] == {'resource_type': 'mcp'}
