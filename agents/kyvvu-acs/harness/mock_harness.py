# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""A mock ACS harness: replay a coherent session against a running Guardian.

Stands in for an ACS-emitting shim. It builds schema-valid JSON-RPC envelopes
for one session, posts them over HTTP (``httpx``), and checks every response
against the vendored ``response-envelope.json``, recomputing the ``chain_hash``
sequence and verifying response signatures. It prints one line per hook and
exits non-zero on a protocol failure.

It imports only ``kyvvu_acs.acs`` (for signing, canonicalisation, the chain and
schema validation) — never the engine, the mapping or the guardian — so it is a
genuine external client.

Run:

    python kyvvu-acs/harness/mock_harness.py --url URL [--secret key_id=hex] \\
        [--scenario full|blocked|ask]

:func:`session_events` exposes the scenario's event sequence for an in-process
test to drive through a ``TestClient``.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable

import httpx
from jsonschema import Draft202012Validator

from kyvvu_acs.acs import schemas, signature
from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.chain import request_hash

_ACS_VERSION = "0.1.0"


@dataclass
class Event:
    """One hook to emit, with an optional fixed request_id for later reference."""

    method: str
    payload: dict[str, Any]
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    # The scenario's expectation for the response decision, or None to not assert.
    expect: str | None = None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def session_events(scenario: str, session_id: str, agent_id: str = "demo-agent") -> list[Event]:
    """Build the event sequence for *scenario* as one coherent session.

    The ``full`` scenario exercises a handshake, every method at least once
    (including a subagent session and MCP), an allowed call with its result, an
    ``ask`` followed by the approving result, and ``sessionEnd``.

    Args:
        scenario: ``"full"``, ``"blocked"`` or ``"ask"``.
        session_id: The session id every hook shares.
        agent_id: The agent id every hook names.

    Returns:
        The ordered list of :class:`Event` to replay (hooks only; the handshake
        and ping are posted by :func:`run`).
    """
    sub = str(uuid.uuid4())
    read_rid = str(uuid.uuid4())
    cred_rid = str(uuid.uuid4())
    events: list[Event] = [
        Event("steps/sessionStart", {}, expect="allow"),
        Event("steps/agentTrigger", {"trigger_type": "user_message"}, expect="allow"),
        Event("steps/userMessage", {"content": [{"type": "text", "value": "hi"}]}, expect="allow"),
        Event("steps/agentResponse", {"content": [{"type": "text", "value": "hello"}]}, expect="allow"),
        Event("steps/turnStart", {"turn_id": "t1", "triggered_by": "user_message"}, expect="allow"),
        # An allowed read, then its result.
        Event("steps/toolCallRequest",
              {"tool": {"name": "Read"}, "arguments": {"path": {"value": "README.md"}},
               "capability": "filesystem.read"}, request_id=read_rid, expect="allow"),
        Event("steps/toolCallResult",
              {"tool": {"name": "Read"}, "exit_status": "success", "outputs": [{"value": "ok"}],
               "request_id_ref": read_rid, "duration_ms": 3}, expect="allow"),
        Event("steps/knowledgeRetrieval", {"query": {"value": "q"}, "results": [{"value": "r"}]},
              expect="allow"),
        Event("steps/memoryContextRetrieval", {"results": [{"value": "m"}]}, expect="allow"),
        Event("steps/memoryStore", {"content": {"value": "note"}}, expect="allow"),
        # Context compaction: preCompact (decision-eligible) then postCompact (audit).
        Event("steps/preCompact", {"entries_to_compact": ["e1"], "triggered_by": "size_threshold"},
              expect="allow"),
        Event("steps/postCompact",
              {"summary": {"value": "s", "provenance": {"provenance_id": "p1", "origin": "user_input"}},
               "entries_compacted": ["e1"], "pre_compact_chain_hash": "a" * 64,
               "post_compact_chain_hash": "b" * 64}, expect="allow"),
        Event("steps/skillRegister",
              {"skill_id": "sk-1",
               "definition": {"digest": {"algorithm": "sha-256", "value": "deadbeef"}},
               "declared_capabilities": ["filesystem.read"]}, expect="allow"),
        Event("steps/skillLoad",
              {"skill_id": "sk-1", "load_trigger": "user", "load_path": [{"skill_id": "sk-1"}],
               "digest": {"algorithm": "sha-256", "value": "deadbeef"}}, expect="allow"),
        Event("protocols/MCP/tools/call", {"params": {"name": "get_weather"}, "server": "weather"},
              expect="allow"),
        Event("protocols/MCP/resources/read", {"server": "docs"}, expect="allow"),
        # A subagent session.
        Event("steps/subagentStart",
              {"subagent_session_id": sub, "parent_session_id": session_id,
               "parent_step_id": "s1", "intent_derivation": "inherit_full"}, expect="allow"),
        Event("steps/subagentStop", {"subagent_session_id": sub, "outcome": "completed"}, expect="allow"),
        # A destructive command: always denied.
        Event("steps/toolCallRequest",
              {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "rm -rf /"}},
               "raw_command": "rm -rf /", "capability": "process.execute"}, expect="deny"),
        # The turn ends; the skill leaves the active set before the session ends.
        Event("steps/turnEnd", {"turn_id": "t1", "outcome": "completed"}, expect="allow"),
        Event("steps/skillUnload", {"skill_id": "sk-1", "reason": "session_end"}, expect="allow"),
    ]
    if scenario in ("full", "ask"):
        # A credential read: gate-only, so ask (with --ask) or deny (without),
        # then the approving result when it ran.
        events.append(Event("steps/toolCallRequest",
                            {"tool": {"name": "vault_get"}, "arguments": {"key": {"value": "db"}},
                             "capability": "credential.read"}, request_id=cred_rid))
        events.append(Event("steps/toolCallResult",
                            {"tool": {"name": "vault_get"}, "exit_status": "success",
                             "outputs": [{"value": "secret"}], "request_id_ref": cred_rid,
                             "duration_ms": 2}, expect="allow"))
    events.append(Event("steps/sessionEnd", {"reason": "completed"}, expect="allow"))
    return events


def scenario_methods(scenario: str) -> set[str]:
    """Every method :func:`run` posts for *scenario*, hooks plus the handshake and ping.

    A test reads this to assert the ``full`` scenario drives every ``steps/*``
    hook and ``system/ping``, rather than re-deriving the list from the event
    builder. ``handshake/hello`` and ``system/ping`` are posted by :func:`run`
    itself, not by :func:`session_events`, so they are added here explicitly.
    """
    methods = {"handshake/hello", "system/ping"}
    methods.update(event.method for event in session_events(scenario, "s", "a"))
    return methods


def _envelope(
    event: Event, *, session_id: str, agent_id: str,
    secret: bytes | None, key_id: str | None,
) -> dict[str, Any]:
    """Build one request envelope, signed when a secret is given."""
    params: dict[str, Any] = {
        "acs_version": _ACS_VERSION,
        "request_id": event.request_id,
        "timestamp": _now(),
        "metadata": {"agent_id": agent_id, "session_id": session_id},
        "payload": event.payload,
    }
    envelope = {"jsonrpc": "2.0", "method": event.method, "id": str(uuid.uuid4()), "params": params}
    if secret is not None and key_id is not None:
        value = signature.compute_mac(envelope, secret, session_id)
        params["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": key_id}
    return envelope


def _response_validator() -> Draft202012Validator:
    """A validator for ``response-envelope.json`` over the vendored registry."""
    schema = schemas._load_schema("response-envelope.json")
    return Draft202012Validator(schema, registry=schemas._registry())


class HarnessError(Exception):
    """A protocol failure the harness detected."""


def run(
    url: str,
    *,
    scenario: str = "full",
    agent_id: str = "demo-agent",
    assert_decisions: bool = True,
    secret: bytes | None = None,
    key_id: str | None = None,
    poster: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
    emit: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """Replay a session against the Guardian at *url* (or via *poster*).

    Args:
        url: The ``/acs`` endpoint (used when *poster* is None).
        scenario: ``"full"``, ``"blocked"`` or ``"ask"``.
        agent_id: The agent id every hook names. In platform mode the Guardian
            serves one agent, so this must be the agent ``--agent-key`` resolves
            to, or the Guardian answers ``SESSION_REFUSED``.
        secret: The shared HMAC secret, or None for unsigned.
        key_id: The key id to sign with, or None for unsigned.
        poster: An override that posts an envelope and returns the JSON response
            (the in-process tests pass a ``TestClient``-backed one); when None,
            an ``httpx`` client posts to *url*.
        emit: Where to print one line per hook.

    Returns:
        The decoded ``result`` objects, in order.

    Raises:
        HarnessError: On a schema-invalid response, a chain-hash mismatch, a bad
            response signature, or a decision that does not match the scenario.
    """
    session_id = str(uuid.uuid4())
    validator = _response_validator()
    results: list[dict[str, Any]] = []
    prev_head: str | None = None
    index = 0

    if poster is None:
        client = httpx.Client(timeout=10.0)

        def _post(env: dict[str, Any]) -> dict[str, Any]:
            resp = client.post(url, json=env)
            out: dict[str, Any] = resp.json()
            return out

        poster = _post

    # Handshake first.
    hello = _envelope(
        Event("handshake/hello", {
            "acs_versions_supported": [_ACS_VERSION],
            "methods_implemented": sorted(schemas.supported_methods()),
            "transports_supported": ["http"],
        }), session_id=session_id, agent_id=agent_id, secret=secret, key_id=key_id,
    )
    hello_resp = poster(hello)
    _require(validator, hello_resp, "handshake/hello")
    emit(f"handshake/hello    -> negotiated {hello_resp.get('result', {}).get('negotiated_version')}")

    # A liveness probe: always allows, never signed, never in the audit chain.
    ping = _envelope(Event("system/ping", {"echo": "ping"}),
                     session_id=session_id, agent_id=agent_id, secret=secret, key_id=key_id)
    ping_resp = poster(ping)
    _require(validator, ping_resp, "system/ping")
    ping_decision = ping_resp.get("result", {}).get("decision")
    if ping_decision != "allow":
        raise HarnessError(f"system/ping: expected allow, got {ping_decision!r}")
    emit(f"{'system/ping':<28} -> {ping_decision}")

    for event in session_events(scenario, session_id, agent_id):
        env = _envelope(event, session_id=session_id, agent_id=agent_id, secret=secret, key_id=key_id)
        err = schemas.validate(event.method, env)
        if err is not None:
            raise HarnessError(f"harness built an invalid {event.method} envelope: {err}")
        body = poster(env)
        _require(validator, body, event.method)
        result = body["result"]
        results.append(result)

        decision = result.get("decision")
        prev_head = _check_chain(result, env, event.method, index, prev_head)
        if "chain_hash" in result:
            index += 1
        if secret is not None and key_id is not None:
            _check_signature(body, secret, session_id)
        mismatch = event.expect is not None and decision != event.expect
        if assert_decisions and mismatch:
            raise HarnessError(
                f"{event.method}: expected decision {event.expect!r}, got {decision!r}"
            )
        note = f"  (expected {event.expect})" if mismatch else ""
        emit(f"{event.method:<28} -> {decision}{note}")

    emit(f"OK: {len(results)} hooks, scenario={scenario}")
    return results


def _require(validator: Draft202012Validator, body: dict[str, Any], method: str) -> None:
    """Raise unless *body* validates against ``response-envelope.json``."""
    errors = sorted(validator.iter_errors(body), key=lambda e: list(e.absolute_path))
    if errors:
        first = errors[0]
        where = "/".join(str(p) for p in first.absolute_path) or "<root>"
        raise HarnessError(f"{method}: response invalid at {where}: {first.message}")


def _check_chain(
    result: dict[str, Any], envelope: dict[str, Any], method: str, index: int, prev_head: str | None,
) -> str | None:
    """Recompute this step's chain head and check it against the Guardian's."""
    if "chain_hash" not in result:
        return prev_head
    import hashlib

    session_id = envelope["params"]["metadata"]["session_id"]
    content: dict[str, Any] = {
        "entry_id": f"{session_id}:{index}",
        "step_id": envelope["params"]["request_id"],
        "step_type": method,
        "request_hash": request_hash(envelope["params"]),
    }
    timestamp = envelope["params"].get("timestamp")
    if isinstance(timestamp, str):
        content["timestamp"] = timestamp
    prev_bytes = bytes.fromhex(prev_head) if prev_head else b""
    expected = hashlib.sha256(canonicalize(content) + prev_bytes).hexdigest()
    if expected != result["chain_hash"]:
        raise HarnessError(f"{method}: chain_hash mismatch (expected {expected}, got {result['chain_hash']})")
    return expected


def _check_signature(body: dict[str, Any], secret: bytes, session_id: str) -> None:
    """Verify a response's HMAC signature, when present."""
    result = body.get("result")
    if not isinstance(result, dict):
        return
    sig = result.get("signature")
    if not isinstance(sig, dict):
        return
    expected = signature.compute_mac(body, secret, session_id)
    if expected != sig.get("value"):
        raise HarnessError("response signature mismatch")


def _parse_secret(raw: str | None) -> tuple[bytes | None, str | None]:
    """Parse a ``key_id=hex`` ``--secret`` into bytes, or ``(None, None)``."""
    if not raw:
        return None, None
    if "=" not in raw:
        raise SystemExit(f"--secret must be key_id=hex, got {raw!r}")
    key_id, _, hexval = raw.partition("=")
    return bytes.fromhex(hexval), key_id


def main(argv: list[str] | None = None) -> int:
    """CLI entry point. Returns the process exit code."""
    parser = argparse.ArgumentParser(description="Replay an ACS session against a Guardian.")
    parser.add_argument("--url", required=True, help="The Guardian /acs endpoint.")
    parser.add_argument("--secret", default=None, help="key_id=hex to sign with (unsigned when omitted).")
    parser.add_argument("--scenario", default="full", choices=["full", "blocked", "ask"])
    parser.add_argument(
        "--no-assert",
        action="store_true",
        help="Drive every hook through sessionEnd without asserting decision "
        "values — for a live run whose assigned policies differ from the "
        "example manifest (the task still completes, so its trace flushes).",
    )
    parser.add_argument(
        "--agent-id",
        default="demo-agent",
        help="The agent id every hook names (platform mode: the agent --agent-key resolves to).",
    )
    args = parser.parse_args(argv)
    secret, key_id = _parse_secret(args.secret)
    try:
        run(
            args.url, scenario=args.scenario, agent_id=args.agent_id,
            assert_decisions=not args.no_assert, secret=secret, key_id=key_id,
        )
    except HarnessError as exc:
        print(f"HARNESS FAILURE: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
