"""The installed hook command names the script pip actually installed (#1014).

A plain ``pip install`` without root falls back to the user scheme: the
``kyvvu-claude-hook`` script lands in ``~/.local/bin`` while the interpreter's
default scheme still says ``/usr/local/bin``. A hook command derived from the
default scheme then names a file that does not exist, every hook exits 127,
and the session is ungoverned -- while ``kyvvu-claude status`` and ``kyvvu
doctor`` report the hooks as installed.
"""

from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from kyvvu_claude import config as config_mod
from kyvvu_claude import plugin
from kyvvu_claude.config import Config

_EVENTS = {"PreToolUse", "PostToolUse", "SessionStart", "SessionEnd", "SubagentStart", "SubagentStop"}

#: Runs ``kyvvu-claude hooks install`` with the interpreter's default scheme
#: pointing at a directory that holds no scripts -- the view a user-scheme
#: install has from the default scheme.
_INSTALL_UNDER_ANOTHER_SCHEME = """
import sys, sysconfig
default_scripts = sys.argv[1]
real_get_path = sysconfig.get_path
def get_path(name, *args, **kwargs):
    if name == "scripts" and not args and not kwargs:
        return default_scripts
    return real_get_path(name, *args, **kwargs)
sysconfig.get_path = get_path
from kyvvu_claude import config as config_mod
config_mod.save(config_mod.Config(agent_id="agent-test"))
from kyvvu_claude.cli import app
app(["hooks", "install"])
"""


def _commands(settings_path: Path) -> list[str]:
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    return [
        hook["command"]
        for event in _EVENTS
        for matcher in settings["hooks"][event]
        for hook in matcher["hooks"]
        if hook["type"] == "command"
    ]


def test_the_hook_command_names_the_installed_script_whatever_the_default_scheme_says(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    home.mkdir()
    empty_scripts = tmp_path / "default-scheme-bin"
    empty_scripts.mkdir()
    env = {k: v for k, v in os.environ.items() if not k.startswith("KV_")}
    env["HOME"] = str(home)

    completed = subprocess.run(  # noqa: S603 - fixed argv
        [sys.executable, "-c", _INSTALL_UNDER_ANOTHER_SCHEME, str(empty_scripts)],
        env=env, cwd=str(home), capture_output=True, text=True, timeout=120,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    commands = _commands(home / ".claude" / "settings.json")
    assert len(commands) == len(_EVENTS)
    for command in commands:
        program = Path(shlex.split(command)[0])
        assert program.is_file() and os.access(program, os.X_OK), (
            f"the installed hook command names {program}, which is not the installed "
            f"kyvvu-claude-hook script (the default scheme said {empty_scripts})"
        )


@pytest.fixture()
def broken_install(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """An install whose every hook command names a script that does not exist."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.chdir(home)
    monkeypatch.setattr(config_mod, "CONFIG_DIR", home / ".kyvvu-claude")
    monkeypatch.setattr(config_mod, "CONFIG_FILE", home / ".kyvvu-claude" / "config.json")
    config_mod.save(Config(agent_id="agent-test"))
    missing = tmp_path / "gone" / "kyvvu-claude-hook"
    settings_path = home / ".claude" / "settings.json"
    settings_path.parent.mkdir()
    settings_path.write_text(json.dumps({"hooks": {
        event: [{"matcher": "", "hooks": [
            {"type": "command", "command": shlex.join([str(missing), event]), "timeout": 10},
        ]}]
        for event in _EVENTS
    }}), encoding="utf-8")
    return missing


def test_doctor_fails_when_the_hook_commands_name_a_missing_script(broken_install: Path) -> None:
    check = plugin.doctor()

    assert check["status"] == "fail", check
    assert "hooks installed" not in check["detail"]


def test_status_does_not_report_installed_hooks_whose_script_is_missing(broken_install: Path) -> None:
    from kyvvu_claude import cli as claude_cli

    # Status reads the hooks as they stand: keep the repair the command
    # callback makes on any ``kyvvu-claude`` invocation out of this check.
    assert claude_cli._uninstalled_hook_events() != [], (
        "hooks whose command names a missing script were counted as installed"
    )
