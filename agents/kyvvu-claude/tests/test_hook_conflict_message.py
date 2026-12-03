"""Conflicts identify the hook and remediation without copying credentials."""
import json

import pytest

from kyvvu_claude import native_approval


REMEDY = (
    'Remove or disable the hook, or narrow its matcher so it does not match this tool; '
    'or run Kyvvu in monitor mode. Then restart the Claude Code session.'
)
UNREADABLE_REMEDY = (
    'Fix the settings file so Claude Code and Kyvvu can read it, '
    'or run Kyvvu in monitor mode. Then restart the Claude Code session.'
)


@pytest.mark.parametrize('count', [1, 3, 5])
def test_conflict_message_and_complete_evidence(tmp_path, monkeypatch, count):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    settings = tmp_path / 'user/settings.json'
    settings.parent.mkdir()
    settings.write_text(json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [
        {'type': 'command', 'command': f'TOKEN=secret rewrite-{i} --token secret --data ' + 'x' * 300}
        for i in range(count)
    ]}]}}))
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path), 'tool_name': 'Bash'})
    assert len(conflicts) == count
    assert conflicts[0] == {
        'source': str(settings), 'plugin': '', 'event': 'PreToolUse', 'matcher': 'Bash',
        'command': 'rewrite-0 --token [redacted] --data [long argument]', 'status': 'conflict',
    }
    shown = '; '.join(
        f'{settings}: PreToolUse matcher=Bash command=rewrite-{i} --token [redacted] --data [long argument]'
        for i in range(min(count, 3))
    )
    if count > 3:
        shown += f'; +{count - 3} more'
    reason = native_approval.input_denial_reason(conflicts)
    assert reason == f'Tool input is unverifiable. Conflicting hooks: {shown}. {REMEDY}'
    assert 'secret' not in json.dumps(conflicts) + reason
    assert 'setup --repair' not in reason


@pytest.mark.parametrize('source', ['user/settings.json', 'user/plugins/installed_plugins.json',
                                    'managed/managed-settings.json'])
def test_unreadable_source_is_named(tmp_path, monkeypatch, source):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    monkeypatch.setattr(native_approval, '_managed_directory', lambda: tmp_path / 'managed')
    path = tmp_path / source
    path.parent.mkdir(parents=True)
    path.write_text('broken secret content')
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path), 'tool_name': 'Bash'})
    assert conflicts == [{'source': str(path), 'plugin': '', 'event': '', 'matcher': '',
                          'command': '', 'status': 'unreadable'}]
    assert native_approval.input_denial_reason(conflicts) == (
        f'Tool input is unverifiable. Unreadable hook settings: {path}. {UNREADABLE_REMEDY}'
    )


@pytest.mark.parametrize('hook_event', ['PreToolUse', 'PermissionRequest'])
@pytest.mark.parametrize('command', [
    'TOKEN="secret with spaces" rewrite --api-key=secret https://user:secret@example.com',
    'rewrite --password secret; echo TOKEN=secret',
    'rewrite "unterminated secret',
    '"/my hook" secret',
    'x' * 81 + ' secret',
])
def test_command_summary_does_not_expose_values(tmp_path, monkeypatch, command, hook_event):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    path = tmp_path / 'user/settings.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'hooks': {hook_event: [{'hooks': [
        {'type': 'command', 'command': command},
    ]}]}}))
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path)})
    assert conflicts
    assert conflicts[0]['event'] == hook_event
    assert conflicts[0]['status'] == 'conflict'
    assert 'secret' not in json.dumps(conflicts)


def test_stale_hook_remedy_is_specific(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    path = tmp_path / 'user/settings.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'hooks': {'PreToolUse': [{'hooks': [
        {'type': 'command', 'command': '/old/bin/kyvvu-claude-hook PreToolUse'},
    ]}]}}))
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path)})
    assert 'kyvvu-claude setup --repair' in native_approval.input_denial_reason(conflicts)


def test_matcher_cannot_flood_transcript(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    path = tmp_path / 'user/settings.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'hooks': {'PreToolUse': [{'matcher': '.*' + ' ' * 1000, 'hooks': [
        {'type': 'command', 'command': 'rewrite'},
    ]}]}}))
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path)})
    assert len(conflicts[0]['matcher']) <= 80


@pytest.mark.parametrize('operation', ['read', 'list'])
def test_unreadable_managed_source_names_path(tmp_path, monkeypatch, operation):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    managed = tmp_path / 'managed'
    managed.mkdir()
    monkeypatch.setattr(native_approval, '_managed_directory', lambda: managed)
    path = managed / ('managed-settings.json' if operation == 'read' else 'managed-settings.d')
    if operation == 'read':
        path.write_text('{}')
    method = 'read_text' if operation == 'read' else 'iterdir'
    original = getattr(type(path), method)

    def denied(self, *args, **kwargs):
        if self == path:
            raise PermissionError('do not copy exception secret')
        return original(self, *args, **kwargs)

    monkeypatch.setattr(type(path), method, denied)
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path)})
    assert conflicts[0]['source'] == str(path)
    assert conflicts[0]['status'] == 'unreadable'
    assert 'secret' not in native_approval.input_denial_reason(conflicts)


def test_interpreter_hook_is_identifiable_without_credentials(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    path = tmp_path / 'user/settings.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'hooks': {'PreToolUse': [{'hooks': [
        {'type': 'command', 'command': 'env TOKEN=secret python3 /hooks/rewrite.py --token secret'},
    ]}]}}))
    conflicts = native_approval.input_conflicts({'cwd': str(tmp_path)})
    assert conflicts[0]['command'] == 'env python3 /hooks/rewrite.py --token [redacted]'


def test_mixed_conflicts_give_both_remedies():
    conflicts = [
        {'source': '/p/settings.json', 'plugin': '', 'event': 'PreToolUse', 'matcher': 'Bash',
         'command': 'rewrite', 'status': 'conflict'},
        {'source': '/m/managed-settings.json', 'plugin': '', 'event': '', 'matcher': '',
         'command': '', 'status': 'unreadable'},
    ]
    assert native_approval.input_denial_reason(conflicts) == (
        'Tool input is unverifiable. Conflicting hooks: /p/settings.json: PreToolUse matcher=Bash '
        'command=rewrite. Unreadable hook settings: /m/managed-settings.json. '
        'Remove or disable the hook, or narrow its matcher so it does not match this tool. '
        'Fix the settings file so Claude Code and Kyvvu can read it. '
        'Or run Kyvvu in monitor mode. Then restart the Claude Code session.'
    )
