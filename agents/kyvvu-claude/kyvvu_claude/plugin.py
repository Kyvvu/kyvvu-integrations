"""``kyvvu-claude`` commands and host CLI diagnostics."""

from __future__ import annotations

from kyvvu_claude import config as config_mod
from kyvvu_claude.cli import _uninstalled_hook_events, app as app


def _state() -> tuple[config_mod.Config, list[str]]:
    """Read the same registration and hook state for both diagnostics."""
    return config_mod.load(), _uninstalled_hook_events()


def status() -> str:
    """Summarize Claude's registered agent and hook installation."""
    cfg, missing = _state()
    if not cfg.is_initialized:
        return "not configured; run kyvvu-claude setup"
    hooks = "installed" if not missing else "incomplete"
    return f"agent {cfg.agent_id}; hooks {hooks}"


def doctor() -> dict[str, str]:
    """Report whether Claude can run its registered hooks."""
    cfg, missing = _state()
    if not cfg.is_initialized:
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
    return dict(name="Claude", status="ok", detail=f"Agent {cfg.agent_id}; hooks installed")

kind = 'host'
install_hint = 'uv tool install kyvvu-claude'
