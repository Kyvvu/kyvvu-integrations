"""Claude Code uses a small, directly executable hook command."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from kyvvu_claude.cli import app
from kyvvu_claude import cli as claude_cli
from kyvvu_claude import config as config_mod
from kyvvu_claude.config import Config
from tests.plain_runner import PlainCliRunner


def test_hook_console_script_denies_invalid_tool_sessions_without_cli_or_web_modules(
    tmp_path: Path,
) -> None:
    """The installed entry point runs hook decisions without loading CLI or web stacks."""
    config_mod.save(
        Config(agent_id="agent-test", enforce=True, fail_mode="closed"),
        config_dir=tmp_path / ".kyvvu" / "integrations" / "claude-code",
    )
    probe = """
import contextlib
import io
import json
import sys
from importlib.metadata import distribution

entry = next(
    (item for item in distribution('kyvvu-claude').entry_points
     if item.group == 'console_scripts' and item.name == 'kyvvu-claude-hook'),
    None,
)
loaded = entry.load() if entry is not None else None
output = io.StringIO()
if loaded is not None:
    with contextlib.redirect_stdout(output):
        loaded()
forbidden = sorted(
    name for name in sys.modules
    if any(name == root or name.startswith(root + '.')
           for root in ('typer', 'rich', 'fastapi', 'kyvvu_cli'))
)
print(json.dumps({
    'entry_point': entry.name if entry is not None else None,
    'callable': callable(loaded),
    'forbidden': forbidden,
    'hook_output': output.getvalue(),
}))
"""
    result = subprocess.run(  # noqa: S603 - isolated interpreter probes installed entry point
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        input=json.dumps({
            "hook_event_name": "PreToolUse",
            "session_id": "invalid/session",
            "tool_name": "Read",
            "tool_input": {"file_path": "/project/README.md"},
        }),
        timeout=30,
        env={**{key: value for key, value in os.environ.items() if not key.startswith("KV_")},
             "HOME": str(tmp_path)},
        check=False,
    )

    assert result.returncode == 0, result.stderr
    observed = json.loads(result.stdout)
    assert observed["entry_point"] == "kyvvu-claude-hook"
    assert observed["callable"] is True
    assert observed["forbidden"] == []
    assert observed["hook_output"], "the console script did not write a hook decision"
    decision = json.loads(observed["hook_output"])["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert "invalid session_id" in decision["permissionDecisionReason"]


def test_hooks_install_writes_executable_hook_paths_for_every_event(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Claude Code can run every installed hook without resolving a shell command name."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config_mod, "CONFIG_DIR", home / ".kyvvu-claude")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", home / ".kyvvu-claude" / "config.json")
    config_mod.save(Config(agent_id="agent-test"))

    result = PlainCliRunner().invoke(app, ["hooks", "install"])

    assert result.exit_code == 0, result.output
    settings = json.loads((home / ".claude" / "settings.json").read_text(encoding="utf-8"))
    expected_events = {
        "PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionStart", "SessionEnd",
        "SubagentStart", "SubagentStop",
    }
    assert set(settings["hooks"]) == expected_events
    commands = [
        hook["command"]
        for event in expected_events
        for matcher in settings["hooks"][event]
        for hook in matcher["hooks"]
        if hook["type"] == "command"
    ]
    assert len(commands) == len(expected_events)
    # The installer writes the thin shell client when the package is a real
    # on-disk file, falling back to the Python console script. Each command is
    # the script path followed by the event name as an argument.
    installed_script = Path(claude_cli._HOOK_COMMAND)
    for command in commands:
        script_text, _, event_arg = command.rpartition(" ")
        assert event_arg in expected_events, command
        executable = Path(script_text)
        assert executable.is_absolute(), command
        assert executable == installed_script, command
        assert executable.is_file(), command
        assert os.access(executable, os.X_OK), command


def test_hooks_remove_restores_settings_after_installing_absolute_hook_commands(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Removing installed hooks leaves unrelated Claude Code settings intact."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(config_mod, "CONFIG_DIR", home / ".kyvvu-claude")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", home / ".kyvvu-claude" / "config.json")
    config_mod.save(Config(agent_id="agent-test"))
    settings_path = home / ".claude" / "settings.json"
    settings_path.parent.mkdir()
    original = {
        "hooks": {
            "PreToolUse": [{
                "matcher": "",
                "hooks": [{"type": "command", "command": "other-tool hook"}],
            }],
        },
        "theme": "dark",
    }
    settings_path.write_text(json.dumps(original), encoding="utf-8")
    runner = PlainCliRunner()

    installed = runner.invoke(app, ["hooks", "install"])

    assert installed.exit_code == 0, installed.output
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    installed_script = claude_cli._HOOK_COMMAND
    installed_commands = [
        hook["command"]
        for matchers in settings["hooks"].values()
        for matcher in matchers
        for hook in matcher["hooks"]
        if hook["type"] == "command"
    ]
    # Each installed command is the script path plus a per-event argument.
    assert sum(cmd.rpartition(" ")[0] == installed_script for cmd in installed_commands) == 7

    removed = runner.invoke(app, ["hooks", "remove"])

    assert removed.exit_code == 0, removed.output
    assert json.loads(settings_path.read_text(encoding="utf-8")) == original
