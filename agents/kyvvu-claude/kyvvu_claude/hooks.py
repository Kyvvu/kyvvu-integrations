"""Stateless Claude Code hooks: start the sidecar, forward the event, return JSON."""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any

from kyvvu_claude import config, serve_process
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
        mode = cfg.fail_mode if cfg is not None else "closed"
        effect = "deny" if mode == "closed" else "allow"
        message = f"fail_mode={mode} ({effect}): {exc}"
        print(f"[kyvvu] {message}", file=sys.stderr)
        return _failure(event, message) if mode == "closed" else {"systemMessage": f"[kyvvu] {message}"}


def _forward(event: dict[str, Any], cfg: config.Config, root: Path, deadline: float) -> dict[str, Any]:
    """Bound startup, lock contention, recovery and RPC by one wall-clock budget.

    The command owns no session state. Its daemon worker cannot hold process
    exit open when a startup or socket operation stalls; a late startup never
    sends the event. The sidecar remains the sole session-state owner.
    """
    answers: queue.Queue[dict[str, Any] | Exception] = queue.Queue(maxsize=1)

    def forward() -> None:
        try:
            client = serve_process.ensure_started(event["session_id"], cfg, root)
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
        raise TimeoutError("hook total deadline expired") from exc
    if isinstance(answer, Exception):
        raise answer
    return answer
