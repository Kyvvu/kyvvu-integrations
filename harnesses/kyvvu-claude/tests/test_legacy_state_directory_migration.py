"""Per-user state moves from ``~/.kyvvu-claude`` to ``~/.kyvvu/integrations/claude-code``.

An upgraded installation still has everything under the retired directory --
config, policy cache, session state and logs -- and Claude Code settings whose
hooks call the retired ``kyvvu-claude hook`` command. The first ``kyvvu-claude``
command run against such a home moves the state, privately, and points those
hooks at the installed hook script. Doing it again must change nothing.

Every test runs the real console scripts in a subprocess with ``HOME`` set to a
fixture home, because that is how a user meets this: the per-user paths are
resolved from the home directory of the process that runs them.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sysconfig
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude import cli as claude_cli
from kyvvu_claude import config as config_mod
from kyvvu_claude import policy_cache, session, session_log

pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX modes and HOME required")

SCRIPTS = Path(sysconfig.get_path("scripts"))
# The command the installer actually writes into Claude Code settings, and the
# in-process Python hook the tests drive directly. Asserted on by the repoint
# test.
HOOK_SCRIPT = Path(claude_cli._HOOK_COMMAND)
PY_HOOK_SCRIPT = HOOK_SCRIPT
KYVVU_SCRIPT = SCRIPTS / "kyvvu-claude"
RETIRED_COMMAND = "kyvvu-claude hook"
AGENT_ID = "agent-migrated"
SESSION_ID = "sess-after-migration"
HOOK_EVENTS = ("PreToolUse", "PostToolUse", "SessionStart", "SessionEnd")


def _legacy_dir(home: Path) -> Path:
    return home / ".kyvvu-claude"


def _new_dir(home: Path) -> Path:
    return home / ".kyvvu" / "integrations" / "claude-code"


def _blocking_policies() -> list[dict[str, Any]]:
    """A policy that blocks any write whose target path contains ``.env``."""
    return [{
        "id": 1,
        "name": "no-env-writes",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {
            "condition": {
                "rule_type": "field_matches_regex",
                "params": {"field": "properties.target.host", "pattern": r"\.env"},
            },
        },
        "severity": "critical",
        "enabled": True,
    }]


def _populate_legacy_state(home: Path) -> None:
    """Leave ``~/.kyvvu-claude`` as an earlier release would have."""
    root = _legacy_dir(home)
    config_mod.save(
        config_mod.Config(
            api_url="http://127.0.0.1:9",
            log_location="none",
            api_key="KvKey-test-123",
            agent_id=AGENT_ID,
            enforce=True,
            environment="development",
        ),
        config_dir=root,
    )
    policy_cache.write(
        _blocking_policies(), config_dir=root,
        api_url="http://127.0.0.1:9", agent_id=AGENT_ID,
    )
    session.create_session("sess-from-before", config_dir=root)
    session_log.log_session_event("task_start", "earlier release", root / "session.log")
    (root / "session.log.1").write_text("rotated entry from an earlier release\n")
    os.chmod(root / "session.log.1", 0o600)


def _hook_settings(command: str) -> dict[str, Any]:
    """Claude Code settings wiring *command* to every event, beside another tool's hook."""
    hooks: dict[str, Any] = {
        event: [{
            "matcher": "",
            "hooks": [{"type": "command", "command": command, "timeout": 10}],
        }]
        for event in HOOK_EVENTS
    }
    hooks["PreToolUse"].insert(0, {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": "other-tool check", "timeout": 5}],
    })
    return {"theme": "dark", "hooks": hooks}


def _write_settings(path: Path, command: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_hook_settings(command), indent=2), encoding="utf-8")


@pytest.fixture()
def legacy_home(tmp_path: Path) -> tuple[Path, Path]:
    """A home with populated retired state and retired hook commands, and a project."""
    home = tmp_path / "home"
    project = tmp_path / "project"
    home.mkdir()
    project.mkdir()
    _populate_legacy_state(home)
    _write_settings(home / ".claude" / "settings.json", RETIRED_COMMAND)
    _write_settings(project / ".claude" / "settings.json", RETIRED_COMMAND)
    return home, project


def _env(home: Path) -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if not key.startswith("KV_")}
    env["HOME"] = str(home)
    return env


def _run_kyvvu_claude(home: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - runs the installed console script under a fixture HOME
        [str(KYVVU_SCRIPT), *args],
        capture_output=True, text=True, cwd=cwd, env=_env(home), timeout=60, check=False,
    )


def _run_hook(home: Path, cwd: Path, event: dict[str, Any]) -> subprocess.CompletedProcess[str]:
    # The in-process Python hook, which evaluates policy and writes session
    # state.
    return subprocess.run(  # noqa: S603 - runs the installed hook script under a fixture HOME
        [str(PY_HOOK_SCRIPT)],
        input=json.dumps(event), capture_output=True, text=True,
        cwd=cwd, env=_env(home), timeout=60, check=False,
    )


def _snapshot(root: Path) -> dict[str, tuple[bytes, int]]:
    """Every regular file under *root*, by relative path, with its bytes and mode."""
    return {
        str(path.relative_to(root)): (path.read_bytes(), stat.S_IMODE(path.stat().st_mode))
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _commands(settings_path: Path) -> list[str]:
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    return [
        hook["command"]
        for matchers in settings["hooks"].values()
        for matcher in matchers
        for hook in matcher["hooks"]
        if hook.get("type") == "command"
    ]


def test_first_command_moves_every_state_file_privately_and_byte_for_byte(
    legacy_home: tuple[Path, Path],
) -> None:
    """Config, policy cache, sessions and logs all arrive unchanged and stay 0600/0700."""
    home, project = legacy_home
    before = _snapshot(_legacy_dir(home))
    assert {"config.json", "policy_cache.json", "session.log", "session.log.1"} <= set(before)
    assert any(name.startswith("sessions/") for name in before)

    result = _run_kyvvu_claude(home, project, "status")

    assert "Traceback" not in result.stderr, result.stderr
    new_root = _new_dir(home)
    assert new_root.is_dir(), f"{new_root} was not created; stderr: {result.stderr}"
    after = _snapshot(new_root)
    assert {name: content for name, (content, _) in after.items()} == {
        name: content for name, (content, _) in before.items()
    }
    assert {name: mode for name, (_, mode) in after.items()} == dict.fromkeys(after, 0o600)
    for directory in (new_root, new_root / "sessions"):
        assert stat.S_IMODE(directory.stat().st_mode) == 0o700, directory
    legacy = _legacy_dir(home)
    assert not legacy.exists() or not any(p.is_file() for p in legacy.rglob("*")), (
        "state files were copied but left behind in ~/.kyvvu-claude"
    )


def test_first_command_points_user_and_project_hooks_at_the_installed_hook_script(
    legacy_home: tuple[Path, Path],
) -> None:
    """Hooks still calling the retired command now run the absolute hook path."""
    home, project = legacy_home

    _run_kyvvu_claude(home, project, "status")

    for settings_path in (home / ".claude" / "settings.json", project / ".claude" / "settings.json"):
        commands = _commands(settings_path)
        assert RETIRED_COMMAND not in commands, settings_path
        # Repointed hooks carry the script path plus the per-event argument.
        repointed = [cmd for cmd in commands if cmd.rpartition(" ")[0] == str(HOOK_SCRIPT)]
        assert len(repointed) == len(HOOK_EVENTS), settings_path
        assert {cmd.rpartition(" ")[2] for cmd in repointed} == set(HOOK_EVENTS), settings_path
        assert "other-tool check" in commands, f"another tool's hook was lost from {settings_path}"
        assert json.loads(settings_path.read_text(encoding="utf-8"))["theme"] == "dark"


def test_running_the_migration_again_changes_nothing(
    legacy_home: tuple[Path, Path],
) -> None:
    """A second command finds the work done and leaves every file byte-identical."""
    home, project = legacy_home
    _run_kyvvu_claude(home, project, "status")
    user_settings = home / ".claude" / "settings.json"
    project_settings = project / ".claude" / "settings.json"
    migrated = _snapshot(_new_dir(home))
    settings_after_first = (user_settings.read_bytes(), project_settings.read_bytes())
    assert migrated, "the first run moved nothing into ~/.kyvvu/integrations/claude-code"
    assert RETIRED_COMMAND not in _commands(user_settings)

    result = _run_kyvvu_claude(home, project, "status")

    assert "Traceback" not in result.stderr, result.stderr
    assert _snapshot(_new_dir(home)) == migrated
    assert (user_settings.read_bytes(), project_settings.read_bytes()) == settings_after_first
    legacy = _legacy_dir(home)
    assert not legacy.exists() or not any(p.is_file() for p in legacy.rglob("*"))


@pytest.mark.parametrize('mode', ['open', 'closed'])
def test_hook_after_migration_applies_fail_mode_from_the_new_directory(
    legacy_home: tuple[Path, Path], mode: str,
) -> None:
    """Until SessionStart, the migrated fail_mode applies without starting a serve."""
    home, project = legacy_home
    cfg = config_mod.load(_legacy_dir(home))
    cfg.fail_mode = mode
    config_mod.save(cfg, _legacy_dir(home))
    _run_kyvvu_claude(home, project, "status")

    result = _run_hook(home, project, {
        "hook_event_name": "PreToolUse",
        "session_id": SESSION_ID,
        "cwd": str(project),
        "tool_name": "Write",
        "tool_input": {"file_path": str(project / ".env"), "content": "SECRET=1"},
    })

    assert result.returncode == 0, result.stderr
    response = json.loads(result.stdout)
    decision = response.get("hookSpecificOutput", {}).get("permissionDecision")
    assert decision == ('deny' if mode == 'closed' else None), response
    assert f'fail_mode={mode}' in json.dumps(response)
    assert 'not running' in json.dumps(response)
    assert not list((_new_dir(home) / 'serve').glob('*.p'))
    assert not (_legacy_dir(home) / "sessions" / f"{SESSION_ID}.json").exists()
