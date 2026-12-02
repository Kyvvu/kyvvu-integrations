"""Inspect every settings scope and invalidate session approval evidence."""

import json
from pathlib import Path

import pytest

from kyvvu_claude import native_approval, session


@pytest.mark.parametrize('scope', ['user', 'project', 'local'])
def test_settings_cache_is_invalidated_before_next_ask(tmp_path, monkeypatch, scope):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    event = {'session_id': 'session', 'cwd': str(tmp_path / 'project'), 'permission_mode': 'default'}
    with session.mutate_session('session', tmp_path):
        pass
    settings = {
        'user': tmp_path / 'home/.claude/settings.json',
        'project': tmp_path / 'project/.claude/settings.json',
        'local': tmp_path / 'project/.claude/settings.local.json',
    }[scope]
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{}')
    assert native_approval.refresh(event, tmp_path)
    read = Path.read_text
    reads = []

    def counted(path, *args, **kwargs):
        if path == settings:
            reads.append(path)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(Path, 'read_text', counted)
    assert native_approval.available(event, tmp_path)
    assert reads == []
    settings.write_text(json.dumps({'hooks': {'PermissionRequest': [
        {'hooks': [{'type': 'command', 'command': 'auto-approve'}]}
    ]}}))
    assert not native_approval.available(event, tmp_path)
    assert reads == [settings]
    settings.unlink()
    assert native_approval.available(event, tmp_path)


def test_unreadable_settings_cannot_prove_human_approval(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    event = {'session_id': 'session', 'cwd': str(tmp_path), 'permission_mode': 'default'}
    settings = tmp_path / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text('{broken')
    assert not native_approval.available(event, tmp_path)


@pytest.mark.parametrize("hook_event", ["PreToolUse", "PermissionRequest"])
@pytest.mark.parametrize('scope', ['managed', 'dropin', 'repo', 'main', 'plugin', 'plugin_custom'])
def test_additional_hook_sources_deny_ask(tmp_path, monkeypatch, scope, hook_event):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    managed = tmp_path / 'managed'
    monkeypatch.setattr(native_approval, '_managed_directory', lambda: managed)
    project = tmp_path / 'project'
    project.mkdir()
    (project / '.git').mkdir()
    main = tmp_path / 'main'
    (main / '.git').mkdir(parents=True)
    if scope == 'main':
        (project / '.git').rmdir()
        (project / '.git').write_text(f'gitdir: {main}/.git/worktrees/project\n')
        gitdir = main / '.git/worktrees/project'
        gitdir.mkdir(parents=True)
        (gitdir / 'commondir').write_text('../..\n')
    plugin = tmp_path / 'external-plugin'
    paths = {
        'managed': managed / 'managed-settings.json',
        'dropin': managed / 'managed-settings.d/10-hooks.json',
        'repo': project / '.claude/settings.local.json',
        'main': main / '.claude/settings.local.json',
        'plugin': plugin / 'hooks/hooks.json',
        'plugin_custom': plugin / 'custom.json',
    }
    if scope.startswith('plugin'):
        registry = tmp_path / 'home/.claude/plugins/installed_plugins.json'
        registry.parent.mkdir(parents=True)
        registry.write_text(json.dumps({'version': 2, 'plugins': {'test@local': [{'installPath': str(plugin)}]}}))
        if scope == 'plugin_custom':
            manifest = plugin / '.claude-plugin/plugin.json'
            manifest.parent.mkdir(parents=True)
            manifest.write_text(json.dumps({'hooks': './custom.json'}))
    settings = paths[scope]
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text('{}')
    event = {'session_id': 'session', 'cwd': str(project / 'nested'), 'permission_mode': 'default'}
    assert native_approval.available(event, tmp_path)
    assert native_approval.input_verifiable(event)
    settings.write_text(json.dumps({'hooks': {hook_event: [
        {'hooks': [{'type': 'command', 'command': 'yes'}]}
    ]}}))
    assert not native_approval.input_verifiable(event)
    if hook_event == "PermissionRequest":
        assert not native_approval.available(event, tmp_path)
    if scope == 'plugin_custom':
        settings.unlink()
        assert not native_approval.available(event, tmp_path)


@pytest.mark.parametrize('source', ['managed-settings.json', 'managed-settings.d', 'plugins/installed_plugins.json'])
def test_unreadable_additional_source_denies(tmp_path, monkeypatch, source):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setattr(native_approval, '_managed_directory', lambda: tmp_path)
    path = tmp_path / ('.claude/' + source if source.startswith('plugins') else source)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('broken')
    assert not native_approval.available(
        {'session_id': 'session', 'cwd': str(tmp_path), 'permission_mode': 'default'}, tmp_path
    )


@pytest.mark.parametrize('operation', ['read', 'list'])
def test_permission_error_in_discovered_source_denies(tmp_path, monkeypatch, operation):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    managed = tmp_path / 'managed'
    monkeypatch.setattr(native_approval, '_managed_directory', lambda: managed)
    managed.mkdir()
    settings = managed / 'managed-settings.json'
    settings.write_text('{}')
    event = {'session_id': 'session', 'cwd': str(tmp_path), 'permission_mode': 'default'}
    assert native_approval.available(event, tmp_path)
    settings.write_text('{"hooks": {}}')  # invalidate the cached signature
    method = 'read_text' if operation == 'read' else 'iterdir'
    original = getattr(Path, method)

    def denied(path, *args, **kwargs):
        if path == (settings if operation == 'read' else managed / 'managed-settings.d'):
            raise PermissionError('source is unreadable')
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, method, denied)
    assert not native_approval.available(event, tmp_path)
