"""``kyvvu-claude`` commands and harness integration diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

from kyvvu_claude.diagnostics import serve_failure, serve_information
from kyvvu_claude import config as config_mod
from kyvvu_claude.cli import (
    _hook_settings_paths, _is_managed_command, _uninstalled_hook_events, app as app,
)


def _has_managed_hooks(path: Path) -> bool:
    """Recognize setup even if a hook is incomplete or its program is gone."""
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    hooks = settings.get("hooks", {}) if isinstance(settings, dict) else {}
    if not isinstance(hooks, dict):
        return False
    return any(
        isinstance(hook, dict) and _is_managed_command(hook.get("command"))
        for matchers in hooks.values() if isinstance(matchers, list)
        for matcher in matchers if isinstance(matcher, dict)
        for entries in [matcher.get("hooks")] if isinstance(entries, list)
        for hook in entries
    )


def _state() -> tuple[config_mod.Config, list[str]]:
    """Read the same registration and hook state for both diagnostics."""
    return config_mod.load(), _uninstalled_hook_events()


def status() -> str:
    """Summarize Claude's registered agent and hook installation."""
    cfg, missing = _state()
    if not cfg.is_initialized:
        return "not configured; run kyvvu-claude setup"
    hooks = "installed" if not missing else "incomplete"
    failure = serve_failure(cfg, config_mod.CONFIG_DIR)
    serve = f"FAIL: {failure}" if failure else (serve_information(config_mod.CONFIG_DIR) or "OK")
    return f"agent {cfg.agent_id}; hooks {hooks}; serve {serve}"


def doctor() -> dict[str, str]:
    """Report whether Claude can run its registered hooks."""
    cfg, missing = _state()
    if not cfg.is_initialized:
        if not (config_mod.CONFIG_DIR / "config.json").exists() and not any(
            _has_managed_hooks(path) for path in _hook_settings_paths()
        ):
            return dict(name="Claude", status="info", detail="Claude Code is not set up")
        return dict(
            name="Claude", status="warn", detail="Agent not registered",
            remedy="Run kyvvu-claude setup.",
        )
    if missing:
        return dict(
            name="Claude", status="fail",
            detail=f"Agent {cfg.agent_id}; missing hooks: {', '.join(missing)}",
            remedy="Run kyvvu-claude hooks install.",
        )
    failure = serve_failure(cfg, config_mod.CONFIG_DIR)
    if failure:
        return dict(name="Claude", status="fail", detail=f"Serve FAIL: {failure}",
                    remedy="Check the session serve log, then start a new Claude session.")
    information = serve_information(config_mod.CONFIG_DIR)
    return dict(name="Claude", status="info" if information else "ok",
                detail=f"Agent {cfg.agent_id}; hooks installed; serve {information or 'OK'}")

kind = 'harness'
install_hint = 'uv tool install kyvvu-claude'
