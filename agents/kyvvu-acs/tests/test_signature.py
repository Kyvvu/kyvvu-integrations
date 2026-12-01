# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""HMAC signing/verification, including the spec §10 worked vector."""

from __future__ import annotations

import pytest

from kyvvu_acs.acs import signature
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode

from tests.conftest import VECTOR_KEY_HEX, VECTOR_SECRET, VECTOR_SESSION, make_request


def test_section_10_key_derivation_vector() -> None:
    """The spec §10 HKDF vector: secret 00..1f, the pinned session id -> key."""
    key = signature.derive_session_key(VECTOR_SECRET, VECTOR_SESSION)
    assert key.hex() == VECTOR_KEY_HEX


def test_sign_then_verify_roundtrip() -> None:
    """A signed request verifies, and tampering breaks it."""
    secrets = {"k1": VECTOR_SECRET}
    env = make_request("steps/userMessage", {"content": "hi"}, session_id=VECTOR_SESSION)
    value = signature.compute_mac(env, VECTOR_SECRET, VECTOR_SESSION)
    env["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": "k1"}
    # Verifies as-is.
    signature.verify(env, secrets, allow_unsigned=False)


def test_tampered_envelope_rejected() -> None:
    """Mutating a signed envelope's payload invalidates the signature."""
    secrets = {"k1": VECTOR_SECRET}
    env = make_request("steps/userMessage", {"content": "hi"}, session_id=VECTOR_SESSION)
    value = signature.compute_mac(env, VECTOR_SECRET, VECTOR_SESSION)
    env["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": "k1"}
    env["params"]["payload"]["content"] = "tampered"
    with pytest.raises(AcsError) as exc:
        signature.verify(env, secrets, allow_unsigned=False)
    assert exc.value.code == AcsErrorCode.SIGNATURE_INVALID


def test_unknown_key_id_rejected() -> None:
    """A signature naming a key_id the Guardian does not hold is invalid."""
    secrets = {"k1": VECTOR_SECRET}
    env = make_request("steps/userMessage", {"content": "hi"}, session_id=VECTOR_SESSION)
    value = signature.compute_mac(env, VECTOR_SECRET, VECTOR_SESSION)
    env["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": "nope"}
    with pytest.raises(AcsError) as exc:
        signature.verify(env, secrets, allow_unsigned=False)
    assert exc.value.code == AcsErrorCode.SIGNATURE_INVALID


def test_unsigned_rejected_when_required() -> None:
    """An unsigned request is rejected when signatures are required."""
    env = make_request("steps/userMessage", {"content": "hi"})
    with pytest.raises(AcsError) as exc:
        signature.verify(env, {"k1": VECTOR_SECRET}, allow_unsigned=False)
    assert exc.value.code == AcsErrorCode.SIGNATURE_INVALID


def test_unsigned_accepted_when_allowed() -> None:
    """--allow-unsigned accepts an unsigned request (no raise)."""
    env = make_request("steps/userMessage", {"content": "hi"})
    signature.verify(env, {}, allow_unsigned=True)


def test_sign_unknown_key_raises() -> None:
    """Signing a response with an unknown key_id is SIGNATURE_INVALID."""
    response = {"jsonrpc": "2.0", "id": "1", "result": {"type": "final", "decision": "allow"}}
    with pytest.raises(AcsError) as exc:
        signature.sign(response, "nope", {"k1": VECTOR_SECRET}, VECTOR_SESSION)
    assert exc.value.code == AcsErrorCode.SIGNATURE_INVALID


def test_wrong_algorithm_rejected() -> None:
    """A non-HMAC algorithm on the request is rejected."""
    env = make_request("steps/userMessage", {"content": "hi"})
    env["params"]["signature"] = {"algorithm": "ECDSA-P256", "value": "x", "key_id": "k1"}
    with pytest.raises(AcsError) as exc:
        signature.verify(env, {"k1": VECTOR_SECRET}, allow_unsigned=False)
    assert exc.value.code == AcsErrorCode.SIGNATURE_INVALID
