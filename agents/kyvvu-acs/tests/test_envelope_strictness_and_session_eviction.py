# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The wire layer is strict about what it signs, accepts and remembers.

Every test drives real ACS JSON-RPC hooks through a real Guardian
(:func:`kyvvu_acs.cli.build_guardian`), never hand-built engine Behaviors.

- **The signature covers everything but the envelope's own signature.** Spec
  §10 signs the JCS envelope with ``params.signature`` removed. A tool argument
  that happens to be called ``signature`` is payload, so it is signed: altering
  it must break verification, and a client that signs it must verify.
- **Identifiers and timestamps are held to their schema formats.** A
  ``request_id`` that is not a UUID (including the empty string), a
  ``session_id`` that is empty, and a ``timestamp`` that is not RFC 3339 are an
  invalid envelope, which a ``steps/*`` hook answers ``deny`` with
  ``reason_codes: ["envelope_invalid"]``.
- **A closed session leaves nothing behind.** The replay guard and the
  ContextEntry chain keep per-session state; once the Guardian closes a session
  (``steps/sessionEnd``, or the parent's ``steps/subagentStop``) that state is
  evicted, so a long-running Guardian does not grow with every session it has
  ever served.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.acs import signature
from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.chain import SessionChain
from kyvvu_acs.acs.envelope import AcsError
from kyvvu_acs.acs.replay import ReplayGuard

from tests._support import (
    assert_valid_response,
    guardian_on_manifest,
    make_request,
    now_iso,
    post,
    tool_call_request,
)

# The spec §10 vector secret and a key id naming it.
_SECRET = bytes(range(0x20))
_KEY_ID = "k1"
_SIGNATURE_INVALID = -32004


# ── An independent client-side signer (spec §10) ─────────────────────────────


def _client_session_key(secret: bytes, session_id: str) -> bytes:
    """HKDF-SHA256, 32 zero-byte salt, info = session id, 32-byte output."""
    prk = hmac.new(b"\x00" * 32, secret, hashlib.sha256).digest()
    return hmac.new(prk, session_id.encode("utf-8") + b"\x01", hashlib.sha256).digest()


def _client_sign(envelope: dict[str, Any], session_id: str) -> dict[str, Any]:
    """Sign *envelope* the way a spec-conforming client does.

    The signed input is the JCS canonical envelope with exactly
    ``params.signature`` removed — nothing nested inside the payload is touched.
    """
    params = {k: v for k, v in envelope["params"].items() if k != "signature"}
    unsigned = {**envelope, "params": params}
    key = _client_session_key(_SECRET, session_id)
    mac = hmac.new(key, canonicalize(unsigned), hashlib.sha256).digest()
    envelope["params"]["signature"] = {
        "algorithm": "HMAC-SHA256",
        "value": base64.b64encode(mac).decode("ascii"),
        "key_id": _KEY_ID,
    }
    return envelope


def _signing_guardian(tmp_path: Path) -> TestClient:
    """A real Guardian on the example manifest that requires a signature."""
    return guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})


def _call_with_signature_argument(session_id: str) -> dict[str, Any]:
    """A benign ``toolCallRequest`` whose tool takes an argument named ``signature``."""
    payload = tool_call_request("gpg --verify release.tar.gz.asc")
    payload["arguments"]["signature"] = {"value": "release.tar.gz.asc"}
    return make_request("steps/toolCallRequest", payload, session_id=session_id)


class TestSignatureCoversNestedSignatureArguments:
    """Only the envelope's own ``params.signature`` is outside the signed input."""

    def test_client_signing_an_argument_named_signature_verifies(self, tmp_path: Path) -> None:
        """A spec-conforming signature over a payload with a ``signature`` argument is accepted."""
        client = _signing_guardian(tmp_path)
        session_id = str(uuid.uuid4())
        envelope = _client_sign(_call_with_signature_argument(session_id), session_id)

        body = post(client, envelope)

        assert_valid_response(body)
        assert "error" not in body, body
        assert body["result"]["decision"] == "allow", body

    def test_altering_a_signed_signature_argument_fails_verification(self, tmp_path: Path) -> None:
        """Changing ``payload.arguments.signature.value`` after signing is SIGNATURE_INVALID.

        Signed with the package's own signer, as a Python client using it would:
        whatever that signer covers, a payload argument must be part of it.
        """
        client = _signing_guardian(tmp_path)
        session_id = str(uuid.uuid4())
        envelope = _call_with_signature_argument(session_id)
        envelope["params"]["signature"] = {
            "algorithm": "HMAC-SHA256",
            "value": signature.compute_mac(envelope, _SECRET, session_id),
            "key_id": _KEY_ID,
        }
        assert post(client, copy.deepcopy(envelope)).get("error") is None  # untampered verifies
        envelope["params"]["request_id"] = str(uuid.uuid4())
        envelope["params"]["signature"]["value"] = signature.compute_mac(envelope, _SECRET, session_id)
        envelope["params"]["payload"]["arguments"]["signature"]["value"] = "forged.asc"

        body = post(client, envelope)

        assert_valid_response(body)
        assert "result" not in body, body
        assert body["error"]["code"] == _SIGNATURE_INVALID


# ── Identifier and timestamp formats ─────────────────────────────────────────


def _tool_call(session_id: str, **overrides: Any) -> dict[str, Any]:
    """A benign unsigned ``toolCallRequest`` with *overrides* written into ``params``.

    Overrides are applied after the envelope is built, so an empty string reaches
    the wire as an empty string rather than being replaced by a fresh default.
    """
    envelope = make_request("steps/toolCallRequest", tool_call_request("ls -la"), session_id=session_id)
    envelope["params"].update(overrides)
    return envelope


def _assert_envelope_invalid_deny(body: dict[str, Any]) -> None:
    """A ``steps/*`` hook with an invalid envelope is a schema-valid deny naming it."""
    assert_valid_response(body)
    assert "result" in body, body
    assert body["result"]["decision"] == "deny", body
    assert body["result"]["reason_codes"] == ["envelope_invalid"], body


class TestEnvelopeFormatsAreEnforced:
    """``format: uuid`` and ``format: date-time`` are checked, not just ``type: string``."""

    def test_a_well_formed_envelope_is_allowed(self, tmp_path: Path) -> None:
        """The control: the same call with valid identifiers is allowed."""
        client = guardian_on_manifest(tmp_path)

        body = post(client, _tool_call(str(uuid.uuid4())))

        assert_valid_response(body)
        assert body["result"]["decision"] == "allow", body

    @pytest.mark.parametrize("request_id", ["not-a-uuid", ""], ids=["not-a-uuid", "empty"])
    def test_request_id_that_is_not_a_uuid_is_denied_as_envelope_invalid(
        self, tmp_path: Path, request_id: str,
    ) -> None:
        """A ``request_id`` that is not a UUID is an invalid envelope."""
        client = guardian_on_manifest(tmp_path)

        body = post(client, _tool_call(str(uuid.uuid4()), request_id=request_id))

        _assert_envelope_invalid_deny(body)

    def test_empty_request_id_is_never_accepted_twice(self, tmp_path: Path) -> None:
        """An empty ``request_id`` does not slip past replay dedup by being falsy."""
        client = guardian_on_manifest(tmp_path)
        session_id = str(uuid.uuid4())

        first = post(client, _tool_call(session_id, request_id=""))
        second = post(client, _tool_call(session_id, request_id=""))

        for body in (first, second):
            assert "error" in body or body["result"]["decision"] != "allow", body

    def test_empty_session_id_is_refused(self, tmp_path: Path) -> None:
        """An empty ``session_id`` is refused, not merged into a shared default task."""
        client = guardian_on_manifest(tmp_path)
        envelope = _tool_call(str(uuid.uuid4()))
        envelope["params"]["metadata"]["session_id"] = ""

        body = post(client, envelope)

        _assert_envelope_invalid_deny(body)

    def test_session_start_with_empty_session_id_is_refused(self, tmp_path: Path) -> None:
        """Opening a session with an empty ``session_id`` is refused too."""
        client = guardian_on_manifest(tmp_path)
        envelope = make_request("steps/sessionStart", {}, session_id="")

        body = post(client, envelope)

        _assert_envelope_invalid_deny(body)

    def test_timestamp_that_is_not_rfc3339_is_denied_as_envelope_invalid(self, tmp_path: Path) -> None:
        """A fresh timestamp without the RFC 3339 ``T`` separator is an invalid envelope."""
        client = guardian_on_manifest(tmp_path)
        fresh = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S+00:00")

        body = post(client, _tool_call(str(uuid.uuid4()), timestamp=fresh))

        _assert_envelope_invalid_deny(body)


# ── Per-session state is evicted when the session closes ─────────────────────


class _Instances:
    """Every ReplayGuard and SessionChain constructed while the fixture is active."""

    def __init__(self) -> None:
        self.guards: list[ReplayGuard] = []
        self.chains: list[SessionChain] = []


@pytest.fixture
def wire_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Instances]:
    """Capture the Guardian's replay guard and chain, wherever they are constructed."""
    seen = _Instances()
    guard_init = ReplayGuard.__init__
    chain_init = SessionChain.__init__

    def _guard_init(self: ReplayGuard, *args: Any, **kwargs: Any) -> None:
        guard_init(self, *args, **kwargs)
        seen.guards.append(self)

    def _chain_init(self: SessionChain, *args: Any, **kwargs: Any) -> None:
        chain_init(self, *args, **kwargs)
        seen.chains.append(self)

    monkeypatch.setattr(ReplayGuard, "__init__", _guard_init)
    monkeypatch.setattr(SessionChain, "__init__", _chain_init)
    yield seen


def _hook(client: TestClient, method: str, payload: dict[str, Any], session_id: str) -> str:
    """Post one hook, assert it was answered, and return its request_id."""
    request_id = str(uuid.uuid4())
    body = post(client, make_request(method, payload, session_id=session_id, request_id=request_id))
    assert "result" in body, body
    return request_id


def _sessions_still_held(state: _Instances, closed: dict[str, str]) -> set[str]:
    """The closed sessions the replay guard or the chain still holds state for.

    *closed* maps each closed session id to a request_id it sent. The chain
    holds a session while it reports a head for it; the replay guard holds one
    while it still remembers that session's request_id as already seen.
    Replay probes run last because recording a probe is itself new state.
    """
    held = {
        session_id
        for chain in state.chains
        for session_id in closed
        if chain.head(session_id) is not None
    }
    for guard in state.guards:
        for session_id, request_id in closed.items():
            try:
                guard.check_and_record(session_id, request_id, None, now_iso())
            except AcsError:
                held.add(session_id)
    return held


class TestClosedSessionsAreEvicted:
    """Replay and chain state live exactly as long as the session."""

    def test_open_session_state_is_held(self, tmp_path: Path, wire_state: _Instances) -> None:
        """The control: a session that has not ended is still remembered by both."""
        client = guardian_on_manifest(tmp_path)
        session_id = str(uuid.uuid4())
        _hook(client, "steps/sessionStart", {}, session_id)
        request_id = _hook(client, "steps/toolCallRequest", tool_call_request("ls -la"), session_id)

        assert wire_state.guards and wire_state.chains
        assert _sessions_still_held(wire_state, {session_id: request_id}) == {session_id}

    def test_a_thousand_closed_sessions_leave_no_state(self, tmp_path: Path, wire_state: _Instances) -> None:
        """After 1000 sessions open and close, neither guard nor chain holds any of them."""
        client = guardian_on_manifest(tmp_path)
        closed: dict[str, str] = {}
        for _ in range(1000):
            session_id = str(uuid.uuid4())
            _hook(client, "steps/sessionStart", {}, session_id)
            closed[session_id] = _hook(
                client, "steps/toolCallRequest", tool_call_request("ls -la"), session_id,
            )
            _hook(client, "steps/sessionEnd", {"reason": "completed"}, session_id)

        assert wire_state.guards and wire_state.chains
        assert _sessions_still_held(wire_state, closed) == set()

    def test_subagent_stop_evicts_the_subagent_session(self, tmp_path: Path, wire_state: _Instances) -> None:
        """A subagent that never sent sessionEnd is evicted by its parent's subagentStop."""
        client = guardian_on_manifest(tmp_path)
        parent = str(uuid.uuid4())
        child = str(uuid.uuid4())
        _hook(client, "steps/sessionStart", {}, parent)
        _hook(client, "steps/subagentStart", {
            "subagent_session_id": child,
            "parent_session_id": parent,
            "parent_step_id": "spawn",
            "intent_derivation": "inherit_full",
        }, parent)
        child_request = _hook(client, "steps/toolCallRequest", tool_call_request("ls -la"), child)
        assert _sessions_still_held(wire_state, {child: child_request}) == {child}

        _hook(client, "steps/subagentStop", {"subagent_session_id": child, "outcome": "completed"}, parent)

        assert _sessions_still_held(wire_state, {child: child_request}) == set()
