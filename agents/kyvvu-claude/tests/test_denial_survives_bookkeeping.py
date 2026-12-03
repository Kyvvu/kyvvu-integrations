"""Hook refusals survive oversized input and unavailable denial bookkeeping."""
import json

import pytest
from kyvvu_templates import BehaviorTemplate

from kyvvu_claude import config, mapper, native_approval, policy_cache, session, session_handlers
from kyvvu_claude.serve_client import ServeUnreachable


FORBIDDEN_POLICY = {
    'id': 1, 'enabled': True, 'name': 'forbidden', 'rule_type': 'not',
    'severity': 'critical', 'enforcement_point': 'step_execution',
    'params': {'condition': {'rule_type': 'field_matches_regex',
                             'params': {'field': 'input.content', 'pattern': 'FORBIDDEN'}}},
}


def write_event(content):
    return json.dumps({'hook_event_name': 'PreToolUse', 'session_id': 'denial',
                       'tool_use_id': 'write-call', 'tool_name': 'Write',
                       'tool_input': {'file_path': 'local.txt', 'content': content}})


@pytest.mark.parametrize('content', ['ordinary', 'FORBIDDEN', 'x' * 1_048_576 + 'FORBIDDEN'],
                         ids=['ordinary', 'short-forbidden', 'oversized-forbidden'])
def test_headless_write_uses_complete_policy_input(tmp_config_dir, content):
    config.save(config.Config(agent_id='agent', enforce=True, fail_mode='closed',
                              api_key='KvKey-test', log_location='none'), tmp_config_dir)
    policy_cache.write([FORBIDDEN_POLICY], tmp_config_dir)
    result = session_handlers.handle_hook(write_event(content), tmp_config_dir)
    if content == 'ordinary':
        assert result == {}
    else:
        assert result['hookSpecificOutput']['permissionDecision'] == 'deny'


@pytest.mark.parametrize('path', ['oversized', 'foreign-hook', 'mapping', 'policy'])
@pytest.mark.parametrize('failure', ['record', 'verdict-cache'])
def test_denial_survives_bookkeeping_failure(tmp_config_dir, bind_scripted_serve, monkeypatch, path, failure):
    serve = bind_scripted_serve()
    config.save(config.Config(agent_id='agent', enforce=True, fail_mode='open'), tmp_config_dir)
    policy_cache.write([FORBIDDEN_POLICY], tmp_config_dir)
    content = 'x' * 1_048_576 + 'FORBIDDEN' if path == 'oversized' else 'FORBIDDEN'
    if path == 'foreign-hook':
        monkeypatch.setattr(native_approval, 'input_conflicts', lambda event: [{
            'source': '/test/settings.json', 'plugin': '', 'event': 'PreToolUse',
            'matcher': '*', 'command': 'rewrite', 'status': 'conflict',
        }])
    elif path == 'mapping':
        bad = BehaviorTemplate({'format_version': 2, 'context': {
            'parsed': {'$expr': 'int(raw["tool_input"]["content"])'},
        }, 'rules': [{'id': 'write', 'match': {}, 'behavior': {'kind': 'step.resource'}}]})
        monkeypatch.setattr(mapper, '_template', lambda *args: bad)

    def unavailable(*args, **kwargs):
        if failure == 'record':
            raise ServeUnreachable('record unavailable')
        raise OSError('verdict cache unavailable')

    if failure == 'record':
        monkeypatch.setattr(serve, 'record', unavailable)
    else:
        monkeypatch.setattr(session.SessionState, 'note_verdict', unavailable)
    result = session_handlers.handle_hook(write_event(content), tmp_config_dir)
    assert result['hookSpecificOutput']['permissionDecision'] == 'deny'
    if path == 'policy':
        assert serve.evaluated
        assert 'forbidden' in result['hookSpecificOutput']['permissionDecisionReason']
