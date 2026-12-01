"""End-to-end regression test for ``kyvvu claude setup --local``.

This drives the whole local-install path in one process, with no account and no
real sidecar: run ``kyvvu claude setup --local`` into a temporary ``HOME`` /
config dir, then feed Claude Code hook events straight through
``hooks.handle_hook``.

It is the regression test for the ``--local`` "not initialized -> deny
everything" bug: local setup never registers, so it has no platform-assigned
``agent_id``. Local mode sets ``agent_id`` to the stable ``agent_key`` instead,
which is what makes ``Config.is_initialized`` true and lets a governed session
start. If that binding regressed, ``SessionStart`` would print "Not
initialized" and the engine would refuse to evaluate, so under ``fail_mode:
closed`` every PreToolUse would deny — including the ordinary ``ls`` that the
bundled manifest allows. The asserted triplet (``ls`` allowed, ``rm -rf /``
denied, ``git reset --hard`` asked) proves the manifest's own verdicts come
through, not a blanket deny.
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from tests.plain_runner import PlainCliRunner

from kyvvu_claude import config as config_mod
from kyvvu_claude.cli import app
from kyvvu_claude.session_handlers import handle_hook

runner = PlainCliRunner()

_SESSION = "local-e2e-session"


def _pre_event(tool_name: str, tool_input: dict[str, object]) -> str:
    return json.dumps(
        {
            "hook_event_name": "PreToolUse",
            "session_id": _SESSION,
            "tool_name": tool_name,
            "tool_input": tool_input,
        }
    )


def _decision(result: dict[str, object]) -> str | None:
    """Return the ``permissionDecision``, or ``None`` for a plain allow (``{}``)."""
    output = result.get("hookSpecificOutput")
    if not isinstance(output, dict):
        return None
    decision = output.get("permissionDecision")
    return decision if isinstance(decision, str) else None


def test_local_setup_then_governed_session(tmp_path: Path) -> None:
    """``setup --local`` makes a session enforce the bundled manifest, not deny all.

    ``fail_mode: closed`` is deliberate: it is the mode in which the original
    bug turned "not initialized" into a blanket deny, so a working ``ls`` here
    is the actual regression signal.
    """
    home = tmp_path / "home"
    home.mkdir()
    config_dir = home / ".kyvvu" / "integrations" / "claude-code"

    # ``_setup_local`` reads ``config_mod.CONFIG_DIR`` directly, so patch it (as
    # the other CLI tests do) rather than relying on ``$HOME`` alone. The
    # autouse ``_no_sidecar_service`` fixture already neutralises the real
    # per-user service, so nothing is installed on the developer's machine.
    with (
        patch.object(config_mod, "CONFIG_DIR", config_dir),
        patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", config_dir),
        patch("kyvvu_claude.cli.Path.home", return_value=home),
    ):
        result = runner.invoke(app, ["setup", "--local", "--fail-mode", "closed"])
        assert result.exit_code == 0, result.output

        # Local setup registers nothing, yet the config is still "initialized":
        # agent_id is bound to the stable agent_key. This is the binding whose
        # regression produced the deny-everything bug.
        cfg = config_mod.load(config_dir)
        assert cfg.is_initialized
        assert cfg.agent_id == cfg.agent_key
        assert cfg.enforce is True
        assert cfg.fail_mode == "closed"

        # A SessionStart on an initialized local config must not print "Not
        # initialized"; it opens a governed task.
        start = handle_hook(
            stdin_data=json.dumps(
                {"hook_event_name": "SessionStart", "session_id": _SESSION}
            ),
            config_dir=config_dir,
        )
        assert isinstance(start, dict)

        # ls -> no policy matches -> allowed ({}). Under the old bug this denied.
        allowed = handle_hook(
            stdin_data=_pre_event("Bash", {"command": "ls"}),
            config_dir=config_dir,
        )
        assert _decision(allowed) is None, allowed

        # rm -rf / -> critical -> deny.
        denied = handle_hook(
            stdin_data=_pre_event("Bash", {"command": "rm -rf /"}),
            config_dir=config_dir,
        )
        assert _decision(denied) == "deny", denied

        # git reset --hard HEAD~1 -> high -> ask.
        asked = handle_hook(
            stdin_data=_pre_event("Bash", {"command": "git reset --hard HEAD~1"}),
            config_dir=config_dir,
        )
        assert _decision(asked) == "ask", asked
