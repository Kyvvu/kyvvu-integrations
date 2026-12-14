"""Kyvvu plugin for Hermes Agent.

``kyvvu-hermes setup`` copies this directory to ``<hermes home>/plugins/kyvvu``.
The module uses the standard library only, because it runs inside Hermes'
own Python environment. It holds no state: every hook forwards its event over
a private Unix socket (AF_UNIX) to the Kyvvu sidecar and returns the answer.
"""
from __future__ import annotations

import fcntl
import http.client
import json
import logging
import math
import os
import socket
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

PLUGIN_VERSION = "0.1.0"
EVENT_PATH = "/hermes/event"
RESULT_LIMIT = 20000
logger = logging.getLogger("kyvvu.hermes")

# Keyword arguments forwarded per hook. Conversation text, request bodies and
# provider response objects stay in Hermes.
FIELDS: dict[str, tuple[str, ...]] = {
    "pre_tool_call": ("tool_name", "args", "session_id", "task_id", "tool_call_id", "turn_id", "api_request_id"),
    "tool_execution": ("tool_name", "args", "session_id", "task_id", "tool_call_id", "turn_id", "api_request_id"),
    "post_tool_call": (
        "tool_name", "session_id", "task_id", "tool_call_id", "turn_id", "api_request_id", "result", "status",
        "error_type", "error_message", "duration_ms",
    ),
    "post_api_request": (
        "session_id", "task_id", "turn_id", "api_request_id", "platform", "model", "provider", "api_mode",
        "api_call_count", "api_duration", "finish_reason", "message_count", "response_model", "usage",
        "assistant_content_chars", "assistant_tool_call_count",
    ),
    "on_session_start": ("session_id", "model", "platform"),
    "on_session_finalize": ("session_id", "platform", "reason"),
}
DECIDING = frozenset({"pre_tool_call", "tool_execution"})


class Unreachable(Exception):
    """The sidecar could not be started or did not accept a connection."""


class NoVerdict(Exception):
    """The sidecar was reached but returned no usable decision."""


def config_dir() -> Path:
    override = os.environ.get("KYVVU_HERMES_CONFIG_DIR")
    return Path(override) if override else Path.home() / ".kyvvu" / "integrations" / "hermes"


def settings() -> dict[str, Any]:
    """Read what setup wrote for the plugin; read per call, never cached."""
    with open(config_dir() / "plugin.json", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError("plugin.json does not hold an object")
    return data


def plain(value: Any, depth: int = 0) -> Any:
    """Copy a hook value as JSON data; anything else is sent as its text."""
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if depth < 64 and isinstance(value, dict):
        return {str(key): plain(item, depth + 1) for key, item in value.items()}
    if depth < 64 and isinstance(value, (list, tuple)):
        return [plain(item, depth + 1) for item in value]
    return str(value)


def approval_state() -> dict[str, Any]:
    """Whether Hermes' approval prompt would reach a person for this call.

    Hermes approves without asking under yolo and in cron sessions that
    auto-approve. A Kyvvu gate may only be passed by a person, so the sidecar
    denies instead of asking when this reports that nobody would be asked.
    """
    try:
        from tools import approval  # type: ignore[import-not-found]

        if getattr(approval, "_YOLO_MODE_FROZEN", False) or approval.is_current_session_yolo_enabled():
            return {"available": False, "reason": "Hermes approvals are bypassed (yolo)"}
        if os.environ.get("HERMES_CRON_SESSION", "").strip().lower() in {"1", "true", "yes", "on"}:
            return {"available": False, "reason": "a cron session has no user to ask"}
        interactive = getattr(approval, "_is_interactive_cli", None)
        gateway = getattr(approval, "_is_gateway_approval_context", None)
        if callable(interactive) and callable(gateway) and not interactive() and not gateway():
            return {"available": False, "reason": "no interactive user or gateway is present"}
    except Exception as exc:  # noqa: BLE001 - unknown Hermes state means no attested human
        return {"available": False, "reason": f"Hermes approval state could not be read ({type(exc).__name__})"}
    return {"available": True, "reason": ""}


class _Connection(http.client.HTTPConnection):
    def __init__(self, path: str, timeout: float) -> None:
        super().__init__("kyvvu-sidecar", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self._path)


def _request(cfg: dict[str, Any], method: str, path: str, body: Any, timeout: float) -> tuple[int, Any]:
    token = Path(cfg["token_file"]).read_text(encoding="utf-8").strip()
    connection = _Connection(cfg["socket"], timeout)
    try:
        try:
            connection.connect()
        except OSError as exc:
            raise Unreachable(str(exc)) from exc
        payload = json.dumps(body).encode("utf-8") if body is not None else None
        connection.request(method, path, body=payload, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json",
        })
        response = connection.getresponse()
        text = response.read().decode("utf-8", "replace")
        try:
            return response.status, json.loads(text) if text else None
        except ValueError:
            return response.status, text
    except (OSError, http.client.HTTPException) as exc:
        raise NoVerdict(f"{type(exc).__name__}: {exc}") from exc
    finally:
        connection.close()


def _alive(cfg: dict[str, Any]) -> bool:
    try:
        status, _ = _request(cfg, "GET", "/health", None, 2.0)
    except (Unreachable, NoVerdict, OSError):
        return False
    return status == 200


def ensure_sidecar(cfg: dict[str, Any]) -> None:
    """Start the sidecar when its socket does not answer, and wait for it."""
    if _alive(cfg):
        return
    directory = config_dir()
    deadline = time.monotonic() + float(cfg.get("start_timeout_seconds", 30))
    with open(directory / "serve.lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            if _alive(cfg):
                return
            log = os.open(directory / "serve.log", os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                # The command detaches and returns at once; waiting reaps it.
                subprocess.run(  # noqa: S603 - argv written by kyvvu-hermes setup, no shell
                    list(cfg["serve_command"]), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    close_fds=True, timeout=30, check=False,
                    env={**os.environ, "KYVVU_HERMES_CONFIG_DIR": str(directory)},
                )
            except (OSError, subprocess.SubprocessError) as exc:
                raise Unreachable(f"could not start the sidecar: {exc}") from exc
            finally:
                os.close(log)
            while time.monotonic() < deadline:
                if _alive(cfg):
                    return
                time.sleep(0.1)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
    raise Unreachable(f"the sidecar did not answer within its start timeout; see {directory / 'serve.log'}")


def forward(event: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Send one event to the sidecar and return its answer."""
    cfg = settings()
    data = {key: plain(kwargs.get(key)) for key in FIELDS[event] if key in kwargs}
    result = data.get("result")
    if isinstance(result, str) and len(result) > RESULT_LIMIT:
        data["result"] = result[:RESULT_LIMIT]
        data["result_chars"] = len(result)
    body: dict[str, Any] = {"event": event, "data": data, "plugin_version": PLUGIN_VERSION, "pid": os.getpid()}
    if event == "pre_tool_call":
        body["approval"] = approval_state()
    ensure_sidecar(cfg)
    status, answer = _request(cfg, "POST", EVENT_PATH, body, float(cfg.get("timeout_seconds", 15)))
    if status != 200 or not isinstance(answer, dict) or answer.get("decision") not in {"allow", "block", "approve"}:
        raise NoVerdict(f"sidecar answered {status}: {str(answer)[:300]}")
    return answer


def decide(event: str, kwargs: dict[str, Any]) -> dict[str, Any]:
    """Return the sidecar's decision; every failure becomes allow or block here."""
    fail_closed, enforce = True, True
    try:
        cfg = settings()
        fail_closed = cfg.get("fail_mode", "open") == "closed"
        enforce = bool(cfg.get("enforce", True))
        return forward(event, kwargs)
    except NoVerdict as exc:
        blocked = enforce
        reason = f"no verdict from the Kyvvu sidecar ({'deny' if blocked else 'allow'}): {exc}"
    except Exception as exc:  # noqa: BLE001 - a hook that raises would let the call run
        blocked = fail_closed
        mode = "closed" if fail_closed else "open"
        reason = f"fail_mode={mode} ({'deny' if blocked else 'allow'}): {type(exc).__name__}: {exc}"
    logger.warning("[kyvvu] %s", reason)
    return {"decision": "block" if blocked else "allow", "message": f"[kyvvu] {reason}"}


def observe(event: str, kwargs: dict[str, Any]) -> None:
    try:
        forward(event, kwargs)
    except Exception as exc:  # noqa: BLE001 - observer hooks never change the run
        logger.warning("[kyvvu] %s was not recorded: %s: %s", event, type(exc).__name__, exc)


def on_pre_tool_call(**kwargs: Any) -> dict[str, Any] | None:
    answer = decide("pre_tool_call", kwargs)
    if answer["decision"] == "block":
        return {"action": "block", "message": str(answer.get("message") or "[kyvvu] blocked by policy")}
    if answer["decision"] == "approve":
        return {
            "action": "approve",
            "message": str(answer.get("message") or "[kyvvu] approval required by policy"),
            "rule_key": str(answer.get("rule_key") or ""),
        }
    return None


def tool_execution(
    tool_name: str = "", args: Any = None, next_call: Callable[..., Any] | None = None, **kwargs: Any,
) -> Any:
    """Last check before the tool runs, on the arguments it will receive."""
    answer = decide("tool_execution", {**kwargs, "tool_name": tool_name, "args": args})
    if answer["decision"] != "allow":
        message = str(answer.get("message") or "[kyvvu] blocked by policy")
        return json.dumps({"error": message}, ensure_ascii=False)
    if next_call is None:
        return json.dumps({"error": "[kyvvu] Hermes supplied no tool to run"})
    return next_call(args)


def on_post_tool_call(**kwargs: Any) -> None:
    observe("post_tool_call", kwargs)


def on_post_api_request(**kwargs: Any) -> None:
    observe("post_api_request", kwargs)


def on_session_start(**kwargs: Any) -> None:
    observe("on_session_start", kwargs)


def on_session_finalize(**kwargs: Any) -> None:
    observe("on_session_finalize", kwargs)


def register(ctx: Any) -> None:
    """Hermes plugin entry point."""
    ctx.register_hook("pre_tool_call", on_pre_tool_call)
    ctx.register_hook("post_tool_call", on_post_tool_call)
    ctx.register_hook("post_api_request", on_post_api_request)
    ctx.register_hook("on_session_start", on_session_start)
    ctx.register_hook("on_session_finalize", on_session_finalize)
    ctx.register_middleware("tool_execution", tool_execution)
