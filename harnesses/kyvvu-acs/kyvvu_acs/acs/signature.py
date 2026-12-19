# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""HMAC-SHA256 signing and verification over the JCS canonical envelope.

ACS v0.1's RECOMMENDED baseline is a shared-secret HMAC. The signed input is
the JCS canonicalisation of the envelope **with the ``signature`` field
removed** (spec §10). The per-session signing key is derived from a named
secret by HKDF-SHA256 (no salt — 32 zero bytes — with ``info`` the session id's
UTF-8 bytes and a 32-byte output), so one shared secret yields a distinct key
per session.

Secrets are provided as a ``key_id -> bytes`` map (from ``Settings``, which
reads ``KV_ACS_HMAC_SECRETS`` as ``key_id=hex`` pairs). An unknown ``key_id`` or
a mismatching MAC is ``SIGNATURE_INVALID`` (-32004).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from typing import Any

from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode

_ALGORITHM = "HMAC-SHA256"
_HKDF_SALT = b"\x00" * 32
_HKDF_LENGTH = 32


def derive_session_key(secret: bytes, session_id: str) -> bytes:
    """Derive the per-session HMAC key from a shared secret.

    HKDF-SHA256 with a 32-zero-byte salt, ``info`` = the session id's UTF-8
    bytes, and a 32-byte output. This is the exact construction the spec §10
    test vector pins.

    Args:
        secret: The shared secret bytes named by ``key_id``.
        session_id: The session id string.

    Returns:
        A 32-byte session key.
    """
    # HKDF-Extract: PRK = HMAC(salt, IKM)
    prk = hmac.new(_HKDF_SALT, secret, hashlib.sha256).digest()
    # HKDF-Expand for one 32-byte block: T(1) = HMAC(PRK, info || 0x01)
    info = session_id.encode("utf-8")
    t = hmac.new(prk, info + b"\x01", hashlib.sha256).digest()
    return t[:_HKDF_LENGTH]


def _signing_input(envelope: dict[str, Any]) -> bytes:
    """Return the JCS canonical bytes of *envelope* with ``signature`` removed.

    The signature lives at ``params.signature`` in a request, at
    ``result.signature`` in a response and at ``error.signature`` in an error
    response. Each is stripped from a copy so the original is untouched.
    """
    stripped = _without_signature(envelope)
    return canonicalize(stripped)


def _without_signature(envelope: dict[str, Any]) -> dict[str, Any]:
    """Copy *envelope* with only its own ``signature`` removed.

    That is ``params.signature`` on a request, ``result.signature`` on a
    response and ``error.signature`` on an error response. A ``signature`` key
    anywhere else (a tool argument, say) is payload, so it stays in the signed
    input.
    """
    out = dict(envelope)
    for section in ("params", "result", "error"):
        value = out.get(section)
        if isinstance(value, dict):
            out[section] = {k: v for k, v in value.items() if k != "signature"}
    return out


def compute_mac(envelope: dict[str, Any], secret: bytes, session_id: str) -> str:
    """Compute the lowercase-base64 HMAC-SHA256 over the signing input.

    Args:
        envelope: The envelope to sign (request or response).
        secret: The shared secret for the chosen ``key_id``.
        session_id: The session id the key is derived for.

    Returns:
        The base64-encoded MAC string (the ``signature.value`` field).
    """
    key = derive_session_key(secret, session_id)
    mac = hmac.new(key, _signing_input(envelope), hashlib.sha256).digest()
    return base64.b64encode(mac).decode("ascii")


def sign(envelope: dict[str, Any], key_id: str, secrets: dict[str, bytes], session_id: str) -> dict[str, Any]:
    """Attach a ``signature`` block to *envelope*'s ``result`` or ``error``.

    Sets ``signature`` on the response's own container, in place, and returns
    the envelope.

    Args:
        envelope: The response envelope (``{"result": {...}}`` or
            ``{"error": {...}}`` shape).
        key_id: The secret identifier to sign with.
        secrets: The ``key_id -> bytes`` secret map.
        session_id: The session id for key derivation.

    Returns:
        The response envelope with its ``signature`` filled.

    Raises:
        AcsError: ``SIGNATURE_INVALID`` if *key_id* is unknown.
    """
    secret = secrets.get(key_id)
    if secret is None:
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, f"unknown key_id {key_id!r}")
    container = envelope.get("error" if "error" in envelope else "result")
    if not isinstance(container, dict):
        return envelope
    value = compute_mac(envelope, secret, session_id)
    container["signature"] = {"algorithm": _ALGORITHM, "value": value, "key_id": key_id}
    return envelope


def verify(envelope: dict[str, Any], secrets: dict[str, bytes], *, allow_unsigned: bool) -> str | None:
    """Verify a request envelope's signature.

    Reads ``params.signature``. When absent: accepted iff *allow_unsigned*,
    else ``SIGNATURE_INVALID``. When present: the algorithm must be
    HMAC-SHA256, the ``key_id`` must resolve, and the MAC must match in constant
    time.

    Args:
        envelope: The request envelope.
        secrets: The ``key_id -> bytes`` secret map.
        allow_unsigned: Whether an absent signature is acceptable.

    Returns:
        The ``key_id`` the request verified under, which is the only key a
        response may be signed with; ``None`` for an accepted unsigned request.

    Raises:
        AcsError: ``SIGNATURE_INVALID`` on any failure.
    """
    params = envelope.get("params", {})
    params = params if isinstance(params, dict) else {}
    signature = params.get("signature")

    if signature is None:
        if allow_unsigned:
            return None
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, "signature required")

    if not isinstance(signature, dict):
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, "signature must be an object")
    if signature.get("algorithm") != _ALGORITHM:
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, f"unsupported algorithm {signature.get('algorithm')!r}")
    key_id = signature.get("key_id")
    value = signature.get("value")
    if not isinstance(key_id, str) or not isinstance(value, str):
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, "signature missing key_id or value")
    secret = secrets.get(key_id)
    if secret is None:
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, f"unknown key_id {key_id!r}")

    meta = params.get("metadata", {})
    session_id = meta.get("session_id", "") if isinstance(meta, dict) else ""
    expected = compute_mac(envelope, secret, session_id if isinstance(session_id, str) else "")
    if not hmac.compare_digest(expected, value):
        raise AcsError(AcsErrorCode.SIGNATURE_INVALID, "signature mismatch")
    return key_id
