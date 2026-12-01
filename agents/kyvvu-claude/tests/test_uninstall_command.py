"""Uninstall works through either console command and preserves other hooks."""
import json

import pytest
import typer
from typer.testing import CliRunner

from kyvvu_claude.cli import app, _do_install_hooks
from kyvvu_claude.plugin import app as plugin


def plugin_host(*, quiet=False):
    host = typer.Typer()

    @host.callback()
    def root(ctx: typer.Context):
        ctx.meta["kyvvu.quiet"] = quiet

    host.add_typer(plugin, name="claude")
    return host


@pytest.mark.parametrize('nested', [False, True])
@pytest.mark.parametrize('project', [False, True])
def test_uninstall_preserves_settings_and_is_idempotent(tmp_path, monkeypatch, nested, project):
    monkeypatch.setenv('HOME', str(tmp_path))
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    settings = (project_dir if project else tmp_path) / '.claude/settings.json'
    settings.parent.mkdir()
    original = {'permissions': {'allow': ['Bash(ls)']}, 'hooks': {
        'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'my-hook'}]}],
    }}
    settings.write_text(json.dumps(original))
    from kyvvu_claude import config
    monkeypatch.setattr(config, 'CONFIG_DIR', tmp_path / 'config')
    monkeypatch.setattr(config, 'CONFIG_FILE', tmp_path / 'config/config.json')
    (tmp_path / 'config').mkdir()
    _do_install_hooks(project=project)
    if nested:
        command = plugin_host()
        args = ['claude', 'uninstall']
    else:
        command = app
        args = ['uninstall']
    if project:
        args.append('--project')
    first = CliRunner().invoke(command, args)
    assert first.exit_code == 0, first.output
    assert first.stdout == ''
    assert json.loads(settings.read_text()) == original
    before = settings.stat().st_mtime_ns
    second = CliRunner().invoke(command, args)
    assert second.exit_code == 0, second.output
    assert json.loads(settings.read_text()) == original
    assert settings.stat().st_mtime_ns == before


def test_uninstall_preserves_other_commands_in_shared_matchers(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    settings = tmp_path / '.claude/settings.json'
    settings.parent.mkdir()
    other = {'type': 'command', 'command': 'my-hook'}
    original = {'hooks': {'UnusedEvent': [], 'PreToolUse': [
        {'matcher': 'Bash', 'hooks': [other, {'type': 'command', 'command': 'kyvvu-claude-hook PreToolUse'}]},
    ]}}
    settings.write_text(json.dumps(original))
    result = CliRunner().invoke(app, ['uninstall'])
    assert result.exit_code == 0, result.output
    assert json.loads(settings.read_text()) == {'hooks': {'UnusedEvent': [], 'PreToolUse': [
        {'matcher': 'Bash', 'hooks': [other]},
    ]}}


@pytest.mark.parametrize("quiet", [False, True])
def test_grouped_uninstall_respects_quiet(tmp_path, monkeypatch, quiet):
    monkeypatch.setenv('HOME', str(tmp_path))
    result = CliRunner().invoke(plugin_host(quiet=quiet), ["claude", "uninstall"])
    assert result.exit_code == 0, result.output
    assert result.stdout == ""
    assert ("nothing to uninstall" in result.stderr) is not quiet
