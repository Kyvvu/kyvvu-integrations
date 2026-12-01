"""Human-readable local audit log.

Writes structured one-line entries to ``~/.kyvvu/integrations/claude-code/session.log``.
Rotates on session start (keeps one backup at ``session.log.1``).
"""

from __future__ import annotations

from datetime import datetime, timezone
import os
from pathlib import Path

from kyvvu_claude.config import CONFIG_DIR
from kyvvu_claude.secure_storage import secure_dir, secure_open

LOG_FILE = CONFIG_DIR / "session.log"
LOG_BACKUP = CONFIG_DIR / "session.log.1"


def _timestamp() -> str:
    """Return current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _write(line: str, log_file: Path | None = None) -> None:
    """Append a line to the log file."""
    target = log_file or LOG_FILE
    secure_dir(target.parent)
    with os.fdopen(secure_open(target, os.O_WRONLY | os.O_APPEND), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def rotate(log_file: Path | None = None) -> None:
    """Rotate the log file: move current to ``.1`` backup.

    Args:
        log_file: Override for the log file path (used in tests).
    """
    target = log_file or LOG_FILE
    backup = target.with_suffix(".log.1")
    if target.exists():
        fd = secure_open(target, os.O_WRONLY | os.O_APPEND)
        os.close(fd)
        if backup.exists():
            backup.unlink()
        target.rename(backup)


def log_allowed(tool_name: str, summary: str, log_file: Path | None = None) -> None:
    """Record an allowed tool call.

    Args:
        tool_name: Name of the Claude Code tool.
        summary: Brief summary of the tool input.
        log_file: Override for the log file path.
    """
    _write(f"{_timestamp()}  ALLOWED   {tool_name:<12} {summary}", log_file)


def log_unchecked(
    tool_name: str,
    summary: str,
    reason: str,
    log_file: Path | None = None,
) -> None:
    """Record a tool call that ran without being checked against any policy.

    Distinct from :func:`log_allowed` on purpose. "ALLOWED" reads as "checked
    and permitted", and using it for a call that no policy set was applied to
    made a completely ungoverned session look like a clean one in the audit
    log — the single most misleading line this package could write (#414).

    Args:
        tool_name: Name of the Claude Code tool.
        summary: Brief summary of the tool input.
        reason: Why no policy set was applied — the ``policies_unavailable`` /
            ``no_policies_configured`` state, or an evaluation error.
        log_file: Override for the log file path.
    """
    _write(
        f"{_timestamp()}  UNCHECKED {tool_name:<12} {summary}  [reason: {reason}]",
        log_file,
    )


def log_blocked(
    tool_name: str,
    summary: str,
    policy_name: str,
    severity: str,
    log_file: Path | None = None,
) -> None:
    """Record a blocked tool call.

    Args:
        tool_name: Name of the Claude Code tool.
        summary: Brief summary of the tool input.
        policy_name: Name of the blocking policy.
        severity: Policy severity level.
        log_file: Override for the log file path.
    """
    _write(
        f"{_timestamp()}  BLOCKED   {tool_name:<12} {summary}  "
        f"[policy: {policy_name}, severity: {severity}]",
        log_file,
    )


def log_warned(
    tool_name: str,
    summary: str,
    policy_name: str,
    severity: str,
    log_file: Path | None = None,
) -> None:
    """Record a warned tool call (allowed but flagged).

    Args:
        tool_name: Name of the Claude Code tool.
        summary: Brief summary of the tool input.
        policy_name: Name of the warning policy.
        severity: Policy severity level.
        log_file: Override for the log file path.
    """
    _write(
        f"{_timestamp()}  WARNED    {tool_name:<12} {summary}  "
        f"[policy: {policy_name}, severity: {severity}]",
        log_file,
    )


def log_session_event(event: str, detail: str, log_file: Path | None = None) -> None:
    """Record a session lifecycle event.

    Args:
        event: Event name (e.g., ``task_start``, ``task_end``).
        detail: Additional detail string.
        log_file: Override for the log file path.
    """
    _write(f"{_timestamp()}  SESSION   {event:<12} {detail}", log_file)


def tail(n: int = 20, log_file: Path | None = None) -> list[str]:
    """Return the last *n* lines from the log file.

    Args:
        n: Number of lines to return.
        log_file: Override for the log file path.

    Returns:
        List of log lines (most recent last).
    """
    target = log_file or LOG_FILE
    if not target.exists():
        return []
    lines = target.read_text(encoding="utf-8").splitlines()
    return lines[-n:]
