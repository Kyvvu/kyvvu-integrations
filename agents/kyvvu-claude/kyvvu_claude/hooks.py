"""Stateless Claude Code hooks: start the sidecar, forward the event, return JSON."""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

from kyvvu_claude import config, serve_process, session_log
from kyvvu_claude.serve_client import ServeClient, ServeFailed, ServeRejected, ServeUnreachable
from kyvvu_claude.session import valid_session_id
from kyvvu_claude.hook_protocol import HOOK_TIMEOUTS, HOOK_WORK_FRACTION

_EVENTS = frozenset(HOOK_TIMEOUTS)


def _failure(event: dict[str, Any], reason: str) -> dict[str, Any]:
    if event.get("hook_event_name") == "PreToolUse":
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": f"[kyvvu] {reason}",
            }
        }
    if event.get("hook_event_name") == "SessionStart":
        return {"continue": False, "stopReason": f"[kyvvu] {reason}"}
    return {}


def no_verdict_response(event: dict[str, Any], *, enforce: bool, message: str) -> dict[str, Any]:
    """The shared boundary for a running serve that could not decide."""
    if enforce and event.get('hook_event_name') in {'PreToolUse', 'SessionStart'}:
        return _failure(event, message)
    return {'systemMessage': f'[kyvvu] {message}'}


def unavailable_response(event: dict[str, Any], cfg: config.Config, reason: str, root: Path,
                         log_file: Path | None = None) -> dict[str, Any]:
    """One fail-mode decision for unavailable governance, including engine eviction."""
    deny = cfg.fail_mode == 'closed'
    message = f"fail_mode={cfg.fail_mode} ({'deny' if deny else 'allow'}): {reason}"
    print(f"[kyvvu] {message}", file=sys.stderr)
    try:
        session_log.log_session_event(
            str(event.get('hook_event_name', 'hook')), message, log_file or root / 'session.log',
        )
    except OSError:
        pass
    if deny and (not event or event.get('hook_event_name') in {'PreToolUse', 'SessionStart'}):
        return _failure(event, message)
    return {'systemMessage': f'[kyvvu] {message}'}


def handle_hook(
    stdin_data: str | None = None,
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Forward one event without reading or writing any task state."""
    started = time.monotonic()
    event: dict[str, Any] = {}
    cfg: config.Config | None = None
    try:
        parsed = json.loads(stdin_data if stdin_data is not None else sys.stdin.read())
        if not isinstance(parsed, dict):
            raise ValueError("hook event must be an object")
        event = parsed
        if event.get("hook_event_name") not in _EVENTS:
            return {}
        cfg = config.load(config_dir)
        if not valid_session_id(event.get("session_id")):
            return _failure(event, "invalid session_id")
        if not cfg.is_initialized:
            return _failure(event, "run kyvvu-claude setup first") if cfg.fail_mode == "closed" or cfg.enforce else {}
        deadline = started + HOOK_TIMEOUTS[event["hook_event_name"]] * HOOK_WORK_FRACTION
        return _forward(event, cfg, config_dir or config.CONFIG_DIR, deadline)
    except config.ConfigLoadError as exc:
        return _failure(event, str(exc))
    except Exception as exc:  # noqa: BLE001 - command hooks must always exit zero with protocol JSON
        root = config_dir or config.CONFIG_DIR
        reason = str(exc)
        if isinstance(exc, ServeUnreachable):
            path = serve_process._paths(root, event["session_id"]).log
            reason = f"the session's kyvvu-serve is gone: {exc}; see {path}"
        if cfg is None or not isinstance(exc, (ServeFailed, ServeRejected)):
            return unavailable_response(event, cfg or config.Config(fail_mode='closed'), reason, root, log_file)
        effect = "deny" if cfg.enforce else "allow"
        message = f"no verdict from the session's kyvvu-serve ({effect}): {reason}"
        print(f"[kyvvu] {message}", file=sys.stderr)
        try:
            session_log.log_session_event(
                str(event.get("hook_event_name", "hook")), message, log_file or root / "session.log",
            )
        except OSError:
            pass  # A log write must not change the hook's decision.
        return no_verdict_response(event, enforce=cfg.enforce, message=message)



def _forward(event: dict[str, Any], cfg: config.Config, root: Path, deadline: float) -> dict[str, Any]:
    """Bound startup, lock contention, recovery and RPC by one wall-clock budget.

    The command owns no session state. Its daemon worker cannot hold process
    exit open when a startup or socket operation stalls; a late startup never
    sends the event. The sidecar remains the sole session-state owner.
    """
    answers: queue.Queue[dict[str, Any] | Exception] = queue.Queue(maxsize=1)
    client: ServeClient | None = None

    def forward() -> None:
        nonlocal client
        try:
            client = (serve_process.ensure_started(event["session_id"], cfg, root)
                      if event["hook_event_name"] == "SessionStart" else
                      serve_process.reuse(event["session_id"], root))
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("hook total deadline expired")
            answers.put(client.hook(event, timeout=remaining))
        except Exception as exc:  # noqa: BLE001 - return worker errors to the fail_mode boundary
            answers.put(exc)

    threading.Thread(target=forward, daemon=True).start()
    try:
        answer = answers.get(timeout=max(0.0, deadline - time.monotonic()))
    except queue.Empty as exc:
        if client is not None and client.connected:
            raise ServeFailed(None, "hook total deadline expired") from exc
        raise TimeoutError("hook total deadline expired") from exc
    if isinstance(answer, Exception):
        raise answer
    return answer
