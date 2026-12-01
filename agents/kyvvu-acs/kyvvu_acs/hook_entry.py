#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""A stdlib-only Claude Code hook that talks to the Kyvvu ACS Guardian.

Wire this as Claude Code's ``PreToolUse`` and ``PostToolUse`` hook. On
``PreToolUse`` it builds an ACS ``steps/toolCallRequest`` from the tool call and
posts it to the Guardian; on ``PostToolUse`` it builds a ``steps/toolCallResult``
so the Guardian can settle an approval gate. It maps the Guardian's decision to
Claude Code's ``permissionDecision`` (``deny`` → deny, ``ask`` → ask, carrying
the Guardian's reasoning), and it FAILS CLOSED — a deny — when the Guardian is
unreachable or answers a protocol error, so a Guardian that is down cannot
silently let a tool call through.

No Kyvvu import: this is the shape an external harness sends. Configuration is
environment only:

* ``ACS_GUARDIAN_URL`` — the ``/acs`` endpoint (default
  ``http://127.0.0.1:8787/acs``).
* ``ACS_HMAC_SECRET`` / ``ACS_KEY_ID`` — when both set, the envelope is signed
  with HMAC-SHA256 over the JCS canonical form (ACS §10).

Read one hook event as JSON on stdin; write the hook response as JSON on stdout.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from typing import Any

_DEFAULT_URL = "http://127.0.0.1:8787/acs"
_ACS_VERSION = "0.1.0"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _canonical(value: Any) -> bytes:
    """A minimal JCS (RFC 8785) encoder: sorted keys, no whitespace, UTF-8.

    Sufficient for the string/dict/list/number payloads an ACS envelope carries;
    it matches the Guardian's ``rfc8785`` output for those.
    """
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _sign(envelope: dict[str, Any], secret: bytes, key_id: str, session_id: str) -> None:
    """Attach an HMAC-SHA256 signature over the envelope sans signature (ACS §10)."""
    import base64

    prk = hmac.new(b"\x00" * 32, secret, hashlib.sha256).digest()
    key = hmac.new(prk, session_id.encode("utf-8") + b"\x01", hashlib.sha256).digest()[:32]
    body = {k: v for k, v in envelope.items() if k != "signature"}
    body["params"] = {k: v for k, v in body["params"].items() if k != "signature"}
    mac = hmac.new(key, _canonical(body), hashlib.sha256).digest()
    envelope["params"]["signature"] = {
        "algorithm": "HMAC-SHA256", "value": base64.b64encode(mac).decode("ascii"), "key_id": key_id,
    }


def _envelope(method: str, payload: dict[str, Any], *, session_id: str, request_id: str) -> dict[str, Any]:
    envelope: dict[str, Any] = {
        "jsonrpc": "2.0", "method": method, "id": str(uuid.uuid4()),
        "params": {
            "acs_version": _ACS_VERSION, "request_id": request_id, "timestamp": _now(),
            "metadata": {"agent_id": os.environ.get("ACS_AGENT_ID", "claude-code"), "session_id": session_id},
            "payload": payload,
        },
    }
    secret_hex = os.environ.get("ACS_HMAC_SECRET")
    key_id = os.environ.get("ACS_KEY_ID")
    if secret_hex and key_id:
        _sign(envelope, bytes.fromhex(secret_hex), key_id, session_id)
    return envelope


def _post(envelope: dict[str, Any]) -> dict[str, Any]:
    """POST the envelope to the Guardian; raise on any transport failure."""
    url = os.environ.get("ACS_GUARDIAN_URL", _DEFAULT_URL)
    data = json.dumps(envelope).encode("utf-8")
    request = urllib.request.Request(  # noqa: S310 - configured local Guardian HTTP endpoint
        url, data=data, headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10) as response:  # noqa: S310 — our own URL
        body: dict[str, Any] = json.loads(response.read())
    return body


def _tool_call_request(tool_name: str, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Build an ACS toolCallRequest payload from a Claude Code PreToolUse event.

    A ``capability`` hint in the tool input is lifted to the payload's top-level
    ``capability`` field (the ACS shape the Guardian classifies on); everything
    else becomes a wrapped argument.
    """
    capability = tool_input.get("capability")
    arguments = {name: {"value": value} for name, value in tool_input.items() if name != "capability"}
    payload: dict[str, Any] = {"tool": {"name": tool_name}, "arguments": arguments}
    if isinstance(capability, str) and capability:
        payload["capability"] = capability
    command = tool_input.get("command")
    if isinstance(command, str):
        payload["raw_command"] = command
    return payload


def _tool_call_result(tool_name: str, tool_response: Any, request_id: str) -> dict[str, Any]:
    """Build an ACS toolCallResult payload from a Claude Code PostToolUse event."""
    return {
        "tool": {"name": tool_name},
        "exit_status": "success",
        "outputs": [{"value": json.dumps(tool_response, default=str)[:2000]}],
        "request_id_ref": request_id,
    }


def _deny(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"[kyvvu-acs] {reason}",
    }}


def _ask(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "ask",
        "permissionDecisionReason": f"[kyvvu-acs] {reason}",
    }}


def _request_id_for(session_id: str, tool_use_id: str) -> str:
    """The toolCallRequest's request_id for one tool invocation.

    Claude Code gives every invocation its own ``tool_use_id`` and repeats it on
    the matching ``PostToolUse``, so both hook processes derive the same id and
    an identical repeated call is a new request, not a replay of the last one.
    """
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"{session_id}:{tool_use_id}"))


def _missing_identity(event: dict[str, Any]) -> str | None:
    """The first of ``session_id`` / ``tool_use_id`` the event lacks, else None."""
    for key in ("session_id", "tool_use_id"):
        value = event.get(key)
        if not isinstance(value, str) or not value:
            return key
    return None


def handle(event: dict[str, Any]) -> dict[str, Any]:
    """Map one Claude Code hook event to a hook response.

    Returns ``{}`` (allow) for an allow, a deny/ask ``permissionDecision`` for a
    deny/ask, and a deny when the Guardian is unreachable or errors, or when the
    event carries no ``session_id`` or ``tool_use_id`` to name the invocation by.
    """
    hook_event = event.get("hook_event_name", "")
    missing = _missing_identity(event)
    if missing is not None:
        # Nothing to send under: a made-up id would not match the other hook's.
        return {} if hook_event == "PostToolUse" else _deny(f"hook event has no {missing}")
    session_id: str = event["session_id"]
    tool_name = event.get("tool_name", "")
    tool_input = event.get("tool_input", {}) or {}
    request_id = _request_id_for(session_id, event["tool_use_id"])

    if hook_event == "PostToolUse":
        # Settle the gate (or just record the result); the response is advisory.
        try:
            _post(_envelope("steps/toolCallResult",
                            _tool_call_result(tool_name, event.get("tool_response"), request_id),
                            session_id=session_id, request_id=str(uuid.uuid4())))
        except (urllib.error.URLError, OSError, ValueError):
            pass
        return {}

    # PreToolUse: ask the Guardian before the tool runs.
    try:
        body = _post(_envelope("steps/toolCallRequest",
                               _tool_call_request(tool_name, tool_input),
                               session_id=session_id, request_id=request_id))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        return _deny(f"Guardian unreachable: {exc}")

    if "error" in body:
        return _deny(f"Guardian protocol error: {body['error'].get('message', 'unknown')}")
    result = body.get("result", {})
    decision = result.get("decision")
    reason = result.get("reasoning", "")
    if decision == "deny":
        return _deny(reason or "denied by policy")
    if decision == "ask":
        return _ask(reason or "approval required")
    return {}  # allow


def main() -> int:
    """Read a hook event on stdin, write the hook response on stdout."""
    try:
        event = json.loads(sys.stdin.read() or "{}")
    except ValueError:
        print(json.dumps(_deny("hook input was not valid JSON")))
        return 0
    print(json.dumps(handle(event)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
