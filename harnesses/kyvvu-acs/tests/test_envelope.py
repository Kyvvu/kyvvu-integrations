# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Envelope + schema validation and the JSON-RPC error registry."""

from __future__ import annotations

import pytest

from kyvvu_acs.acs import schemas
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode, Request, error_response, success_response
from kyvvu_acs.acs.hooks import STEP_METHODS

from tests.conftest import INVALID_PAYLOADS, VALID_PAYLOADS, make_request


@pytest.mark.parametrize("method", sorted(STEP_METHODS))
def test_valid_payload_accepted(method: str) -> None:
    """Every hook's valid fixture validates cleanly."""
    env = make_request(method, VALID_PAYLOADS[method])
    assert schemas.validate(method, env) is None


@pytest.mark.parametrize("method", sorted(STEP_METHODS))
def test_invalid_payload_rejected(method: str) -> None:
    """Every hook's invalid fixture is rejected with an EnvelopeError."""
    env = make_request(method, INVALID_PAYLOADS[method])
    error = schemas.validate(method, env)
    assert error is not None
    assert "invalid" in error.message


def test_envelope_shape_rejected() -> None:
    """A malformed top-level envelope is rejected regardless of method."""
    env = {"jsonrpc": "1.0", "method": "steps/userMessage", "id": "1", "params": {}}
    assert schemas.validate("steps/userMessage", env) is not None


def test_error_registry_codes() -> None:
    """The ACS error codes match the spec §17.1 registry."""
    assert AcsErrorCode.SESSION_REFUSED == -32000
    assert AcsErrorCode.UNSUPPORTED_VERSION == -32001
    assert AcsErrorCode.PROVENANCE_REQUIRED == -32002
    assert AcsErrorCode.CAPABILITY_NOT_NEGOTIATED == -32003
    assert AcsErrorCode.SIGNATURE_INVALID == -32004
    assert AcsErrorCode.REPLAY_DETECTED == -32005
    assert AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW == -32006
    assert AcsErrorCode.CHAIN_MISMATCH == -32007
    assert AcsErrorCode.PARSE_ERROR == -32700
    assert AcsErrorCode.INVALID_REQUEST == -32600
    assert AcsErrorCode.METHOD_NOT_FOUND == -32601
    assert AcsErrorCode.INVALID_PARAMS == -32602
    assert AcsErrorCode.INTERNAL_ERROR == -32603


def test_error_to_wire_defaults_message() -> None:
    """An error with no message borrows the code's default message."""
    err = AcsError(AcsErrorCode.REPLAY_DETECTED)
    wire = err.to_wire()
    assert wire["code"] == -32005
    assert wire["message"] == "Replay detected"
    assert "data" not in wire


def test_request_parse_rejects_bad_jsonrpc() -> None:
    """Request.parse rejects a non-2.0 envelope as INVALID_REQUEST."""
    with pytest.raises(AcsError) as exc:
        Request.parse({"jsonrpc": "1.0", "method": "x", "id": "1", "params": {}})
    assert exc.value.code == AcsErrorCode.INVALID_REQUEST


def test_request_parse_rejects_missing_id() -> None:
    """A request with no id is INVALID_REQUEST (JSON-RPC requires one here)."""
    with pytest.raises(AcsError) as exc:
        Request.parse({"jsonrpc": "2.0", "method": "x", "params": {}})
    assert exc.value.code == AcsErrorCode.INVALID_REQUEST


def test_response_framing() -> None:
    """success_response/error_response produce JSON-RPC-shaped dicts."""
    ok = success_response("1", {"decision": "allow"})
    assert ok == {"jsonrpc": "2.0", "id": "1", "result": {"decision": "allow"}}
    err = error_response(None, AcsError(AcsErrorCode.PARSE_ERROR))
    assert err["id"] is None
    assert err["error"]["code"] == -32700


def test_request_accessors() -> None:
    """Request convenience accessors read the common envelope fields."""
    env = make_request("steps/userMessage", {"content": "hi"}, agent_id="a", session_id="s" * 1)
    req = Request.parse(env)
    assert req.method == "steps/userMessage"
    assert req.payload == {"content": "hi"}
    assert req.metadata["agent_id"] == "a"
    assert req.acs_version == "0.1.0"
