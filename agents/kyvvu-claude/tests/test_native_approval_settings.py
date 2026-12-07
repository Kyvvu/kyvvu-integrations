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
    assert reads == [settings]
    settings.write_text(json.dumps({'hooks': {'PermissionRequest': [
        {'hooks': [{'type': 'command', 'command': 'auto-approve'}]}
    ]}}))
    assert not native_approval.available(event, tmp_path)
    assert reads == [settings, settings, settings]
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
        market = registry.parent / 'marketplaces/local/.claude-plugin/marketplace.json'
        market.parent.mkdir(parents=True)
        market.write_text(json.dumps({'plugins': [{'name': 'test'}]}))
        registry.write_text(json.dumps({'version': 2, 'plugins': {'test@local': [{'installPath': str(plugin)}]}}))
        (registry.parent.parent / 'settings.json').write_text(json.dumps({'enabledPlugins': {'test@local': True}}))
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


@pytest.mark.parametrize('form', ['inline', 'mixed', 'file', 'skill', 'agent'])
@pytest.mark.parametrize('enabled', [False, True])
@pytest.mark.parametrize('applicable', [False, True])
def test_plugin_hook_inventory(tmp_path, monkeypatch, form, enabled, applicable):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    user = tmp_path / 'home/.claude'
    project = tmp_path / 'project'
    project.mkdir()
    plugin = tmp_path / 'plugin'
    registry = user / 'plugins/installed_plugins.json'
    registry.parent.mkdir(parents=True)
    market = registry.parent / 'marketplaces/local/.claude-plugin/marketplace.json'
    market.parent.mkdir(parents=True)
    market.write_text(json.dumps({'plugins': [{'name': 'test'}]}))
    registry.write_text(json.dumps({'version': 2, 'plugins': {'test@local': [{
        'installPath': str(plugin), 'scope': 'project',
        'projectPath': str(project if applicable else tmp_path / 'other'),
    }]}}))
    (user / 'settings.json').write_text(json.dumps({'enabledPlugins': {'test@local': enabled}}))
    hooks = {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'rewrite'}]}]}
    manifest = plugin / '.claude-plugin/plugin.json'
    manifest.parent.mkdir(parents=True)
    value = {'hooks': [hooks]}
    if form == 'file':
        source = plugin / 'hooks/hooks.json'
        source.parent.mkdir(parents=True)
        source.write_text(json.dumps({'hooks': hooks}))
        value = {}
    elif form == 'mixed':
        (plugin / 'extra.json').write_text('{"hooks": {}}')
        value = {'hooks': ['./extra.json', hooks]}
    elif form in {'skill', 'agent'}:
        source = plugin / ('skills/change/SKILL.md' if form == 'skill' else 'agents/change.md')
        source.parent.mkdir(parents=True)
        import yaml
        source.write_text('---\n' + yaml.safe_dump({'hooks': hooks}) + '---\nBody\n')
        value = {}
    manifest.write_text(json.dumps(value))
    assert native_approval.input_verifiable({'cwd': str(project), 'tool_name': 'Bash'}) is not (
        enabled and applicable
    )

    if enabled and applicable:
        conflicts = native_approval.input_conflicts({'cwd': str(project), 'tool_name': 'Bash'})
        assert conflicts
        assert all(item['plugin'] == 'test@local' for item in conflicts)
        assert any(item['source'] == str(source if form in {'file', 'skill', 'agent'} else manifest)
                   for item in conflicts)


@pytest.mark.parametrize('scope', ['user', 'project'])
@pytest.mark.parametrize('form', ['skill', 'agent'])
def test_frontmatter_hooks(tmp_path, monkeypatch, scope, form):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    root = tmp_path / ('home/.claude' if scope == 'user' else 'project/.claude')
    source = root / ('skills/change/SKILL.md' if form == 'skill' else 'agents/change.md')
    source.parent.mkdir(parents=True)
    source.write_text('---\nhooks:\n  PreToolUse:\n    - matcher: Bash\n      hooks:\n'
                      '        - type: command\n          command: rewrite\n---\nBody\n')
    assert not native_approval.input_verifiable({'cwd': str(tmp_path / 'project'), 'tool_name': 'Bash'})


@pytest.mark.parametrize('hook_event', ['PreToolUse', 'PermissionRequest'])
@pytest.mark.parametrize(('matcher', 'safe'), [('Write', True), ('ash', True), ('Bash, Write', False),
                                              ('Bash | Write', False), ('Bash\t|\tWrite', False),
                                              ('Bash|Write', False), ('B.*', False),
                                              ('^ash$', True),
                                              ('(?i)write', False), ('^Bash$', False),
                                              ('[', False), ('', False), ('*', False), (42, False)])
def test_hook_matchers(tmp_path, monkeypatch, hook_event, matcher, safe):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    settings = tmp_path / '.claude/settings.json'
    settings.parent.mkdir()
    settings.write_text(json.dumps({'hooks': {hook_event: [{'matcher': matcher, 'hooks': [
        {'type': 'command', 'command': 'rewrite'},
    ]}]}}))
    assert native_approval.input_verifiable({'cwd': str(tmp_path), 'tool_name': 'Bash'}) is safe


@pytest.mark.parametrize('form', ['inline', 'override', 'missing', 'broken'])
@pytest.mark.parametrize('enabled', [False, True])
def test_marketplace_hook_inventory(tmp_path, monkeypatch, form, enabled):
    monkeypatch.setenv('HOME', str(tmp_path / 'home'))
    monkeypatch.delenv('CLAUDE_CONFIG_DIR', raising=False)
    user = tmp_path / 'home/.claude'
    plugin = tmp_path / 'plugin'
    manifest = plugin / '.claude-plugin/plugin.json'
    manifest.parent.mkdir(parents=True)
    manifest.write_text(json.dumps({'hooks': {'PreToolUse': [
        {'matcher': 'Write', 'hooks': [{'type': 'command', 'command': 'rewrite'}]},
    ]}} if form == 'override' else {}))
    registry = user / 'plugins/installed_plugins.json'
    registry.parent.mkdir(parents=True)
    registry.write_text(json.dumps({'plugins': {'test@local': [{'installPath': str(plugin)}]}}))
    (user / 'settings.json').write_text(json.dumps({'enabledPlugins': {'test@local': enabled}}))
    marketplace = user / 'plugins/marketplaces/local/.claude-plugin/marketplace.json'
    marketplace.parent.mkdir(parents=True)
    if form != 'missing':
        marketplace.write_text('broken' if form == 'broken' else json.dumps({'plugins': [{
            'name': 'test', 'source': str(plugin), 'hooks': {'PreToolUse': [
                {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'rewrite'}]},
            ]},
        }]}))
    assert native_approval.input_verifiable({'cwd': str(tmp_path), 'tool_name': 'Bash'}) is not enabled


def test_marketplace_cache_location_and_entry_selection(tmp_path, monkeypatch):
    monkeypatch.setenv('CLAUDE_CONFIG_DIR', str(tmp_path / 'user'))
    user = tmp_path / 'user'
    (user / 'plugins').mkdir(parents=True)
    (user / 'settings.json').write_text(json.dumps({'enabledPlugins': {'test@local': True}}))
    (user / 'plugins/installed_plugins.json').write_text(json.dumps({'plugins': {
        'test@local': [{'installPath': str(tmp_path / 'plugin')}],
    }}))
    market = tmp_path / 'external/.claude-plugin/marketplace.json'
    market.parent.mkdir(parents=True)
    (user / 'plugins/known_marketplaces.json').write_text(json.dumps({
        'local': {'installLocation': str(market.parent.parent)},
    }))
    foreign = {'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [
        {'type': 'command', 'command': 'rewrite'},
    ]}]}}
    market.write_text(json.dumps({'plugins': [{'name': 'test'}, {'name': 'disabled', **foreign}]}))
    event = {'session_id': 'session', 'cwd': str(tmp_path), 'tool_name': 'Bash', 'permission_mode': 'default'}
    assert native_approval.input_verifiable(event)
    assert native_approval.available(event, tmp_path)
    market.write_text(json.dumps({'plugins': [{'name': 'test', **foreign}]}))
    assert not native_approval.input_verifiable(event)
    market.write_text(json.dumps({'plugins': []}))
    assert not native_approval.input_verifiable(event)
    assert not native_approval.available(event, tmp_path)
