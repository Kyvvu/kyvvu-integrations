"""Mapping failure denies even when unavailable platform policy would fail open."""
import json

import pytest
from kyvvu_templates import limits

from kyvvu_claude import config, session_handlers


@pytest.mark.parametrize('failure', ['budget', 'value'])
@pytest.mark.parametrize('mode', ['open', 'closed'])
def test_mapping_failure_denies_at_hook_boundary(tmp_path, mode, bind_scripted_serve, monkeypatch, caplog, failure):
    bind_scripted_serve()
    config.save(config.Config(agent_id='agent', enforce=True, fail_mode=mode), tmp_path)
    event = {'hook_event_name': 'PreToolUse', 'session_id': 'session',
             'tool_name': 'Bash', 'tool_input': {'command': 'echo unsafe'}}
    if failure == 'budget':
        monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
        monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    else:
        from kyvvu_templates import BehaviorTemplate
        from kyvvu_claude import mapper
        bad = BehaviorTemplate({'format_version': 2, 'context': {
            'parsed': {'$expr': 'int(raw["tool_input"]["command"])'},
        }, 'rules': [{'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
        monkeypatch.setattr(mapper, '_template', lambda *args: bad)
    result = session_handlers.handle_hook(json.dumps(event), tmp_path)
    assert 'mapping failed' in caplog.text
    assert result['hookSpecificOutput']['permissionDecision'] == 'deny'


@pytest.mark.parametrize('failure', ['budget', 'value'])
@pytest.mark.parametrize('enforce', [False, True])
def test_headless_mapping_failure_denies_even_in_monitor_mode(tmp_path, monkeypatch, enforce, failure):
    from pathlib import Path
    import yaml
    from kyvvu_claude import policy_cache

    manifest = Path(__file__).resolve().parents[1] / 'kyvvu_claude/manifests/claude-code-safety.yaml'
    policies = yaml.safe_load(manifest.read_text())['policies']
    policy_cache.write([{**p, 'id': i + 1, 'enabled': True} for i, p in enumerate(policies)], tmp_path)
    config.save(config.Config(agent_id='agent', enforce=enforce, fail_mode='open',
                              api_key='KvKey-test', log_location='none'), tmp_path)
    if failure == 'budget':
        monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
        monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    else:
        from kyvvu_templates import BehaviorTemplate
        from kyvvu_claude import mapper
        original = mapper._template
        bad = BehaviorTemplate({'format_version': 2, 'context': {
            'parsed': {'$expr': 'int(raw["tool_input"]["command"])'},
        }, 'rules': [{'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
        monkeypatch.setattr(mapper, '_template', lambda *args: bad if args else original())
    event = {'hook_event_name': 'PreToolUse', 'session_id': 'session',
             'tool_name': 'Bash', 'tool_input': {'command': 'echo unsafe'}}
    result = session_handlers.handle_hook(json.dumps(event), tmp_path)
    assert result['hookSpecificOutput']['permissionDecision'] == 'deny'
