# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The Guardian's error path and handshake, driven through real ACS hooks.

Every request here is a real JSON-RPC envelope posted to a real-stack Guardian
built by :func:`kyvvu_acs.cli.build_guardian`. Where a hook must *error*, the
Guardian's decider is made to raise (fault injection at the server/decider
boundary); everything on the wire side of that boundary is the real server.

The contracts:

- A ClientHello listing a wrapped MCP method the Guardian evaluates gets it
  back in ``methods_evaluated``. A method omitted there is allow-by-default for
  the client, so leaving MCP out silently ungoverns every MCP call.
- An evaluated hook that errors under the default fail-closed posture answers
  ``deny``, whether it is a ``steps/*`` hook or a wrapped ``protocols/MCP/*``
  call, and the deny is signed when the request verified.
- A hook that may never deny (``turnEnd`` and the other not-decision-eligible
  or audit-only hooks) answers ``allow`` with ``kyvvu_block_not_applicable``
  when it errors, never ``deny``.
- A schema-invalid ``steps/*`` envelope is refused with ``INVALID_REQUEST``,
  whether or not the hook may deny. The signature is checked before the
  shape, so an unverified one is ``SIGNATURE_INVALID``: unsigned for a
  ``key_id`` the Guardian does not hold, signed with the Guardian's own
  secret for one it does.
- A malformed ClientHello is an invalid request, not an internal error.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any, NoReturn

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.acs import signature
from kyvvu_acs.acs.decider import Hook
from kyvvu_acs.acs.envelope import AcsErrorCode
from kyvvu_acs.guardian import KyvvuGuardian

from tests._support import (
    assert_valid_response,
    guardian_on_manifest,
    make_request,
    now_iso,
    tool_call_request,
)

_KEY_ID = "k1"
_SECRET = b"error-path-test-secret"

_MCP_TOOL_CALL = {
    "server": "workspace-tools",
    "params": {"name": "read_file", "arguments": {"path": "/workspace/report.txt"}},
}


def _post(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/acs", json=envelope)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert_valid_response(body)
    return body


def _sign(envelope: dict[str, Any], *, key_id: str = _KEY_ID, secret: bytes = _SECRET) -> dict[str, Any]:
    """Sign *envelope* the way a client holding *secret* under *key_id* would."""
    session_id = envelope["params"]["metadata"]["session_id"]
    value = signature.compute_mac(envelope, secret, session_id)
    envelope["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": key_id}
    return envelope


def _client_hello(methods_implemented: list[Any]) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "method": "handshake/hello",
        "id": "hello-1",
        "params": {
            "acs_version": "0.1.0",
            "request_id": str(uuid.uuid4()),
            "timestamp": now_iso(),
            "metadata": {"agent_id": "agent-1", "session_id": str(uuid.uuid4())},
            "payload": {
                "acs_versions_supported": ["0.1.0"],
                "methods_implemented": methods_implemented,
                "transports_supported": ["http"],
                "provenance_producer": "none",
            },
        },
    }


@pytest.fixture
def failing_decider(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every Guardian decision fail with an unexpected exception."""
    def _explode(self: KyvvuGuardian, hook: Hook) -> NoReturn:
        raise RuntimeError(f"decider failed on {hook.method}")

    monkeypatch.setattr(KyvvuGuardian, "decide", _explode)


# ── Handshake ────────────────────────────────────────────────────────────────


def test_client_hello_listing_mcp_tool_call_gets_it_back_as_evaluated(tmp_path: Path) -> None:
    """The Guardian advertises that it evaluates protocols/MCP/tools/call."""
    client = guardian_on_manifest(tmp_path)
    body = _post(client, _client_hello(["steps/toolCallRequest", "protocols/MCP/tools/call"]))
    assert "result" in body, body
    evaluated = body["result"]["methods_evaluated"]
    assert "protocols/MCP/tools/call" in evaluated
    assert "steps/toolCallRequest" in evaluated


def test_client_hello_with_a_non_string_method_is_an_invalid_envelope(tmp_path: Path) -> None:
    """methods_implemented [{}] is INVALID_REQUEST, not an internal error."""
    client = guardian_on_manifest(tmp_path)
    body = _post(client, _client_hello([{}]))
    assert "error" in body, body
    assert body["error"]["code"] == int(AcsErrorCode.INVALID_REQUEST)


# ── An erroring hook under the default fail-closed posture ───────────────────


@pytest.mark.usefixtures("failing_decider")
def test_erroring_mcp_tool_call_is_denied_not_a_protocol_error(tmp_path: Path) -> None:
    """A wrapped MCP call whose decision fails is denied, like any evaluated hook."""
    client = guardian_on_manifest(tmp_path)
    body = _post(client, make_request(
        "protocols/MCP/tools/call", _MCP_TOOL_CALL, session_id=str(uuid.uuid4()),
    ))
    assert "error" not in body, body
    assert body["result"]["decision"] == "deny"


@pytest.mark.usefixtures("failing_decider")
def test_schema_invalid_turn_end_is_refused_before_the_decider(tmp_path: Path) -> None:
    """A turnEnd without its required fields is INVALID_REQUEST; it never reaches the decider."""
    client = guardian_on_manifest(tmp_path)
    body = _post(client, make_request("steps/turnEnd", {}, session_id=str(uuid.uuid4())))
    assert "result" not in body, body
    assert body["error"]["code"] == int(AcsErrorCode.INVALID_REQUEST)


@pytest.mark.usefixtures("failing_decider")
def test_schema_valid_turn_end_whose_decision_fails_is_allowed(tmp_path: Path) -> None:
    """A well-formed turnEnd reaches the failing decider and still answers allow."""
    client = guardian_on_manifest(tmp_path)
    body = _post(client, make_request(
        "steps/turnEnd", {"turn_id": "t1", "outcome": "completed"}, session_id=str(uuid.uuid4()),
    ))
    assert "error" not in body, body
    result = body["result"]
    assert result["decision"] == "allow"
    assert result["reason_codes"] == ["guardian_error", "kyvvu_block_not_applicable"]


@pytest.mark.usefixtures("failing_decider")
@pytest.mark.parametrize(("method", "payload"), [
    ("steps/toolCallRequest", tool_call_request("ls -la")),
    ("protocols/MCP/tools/call", _MCP_TOOL_CALL),
])
def test_erroring_hook_from_a_verified_request_gets_a_signed_deny(
    tmp_path: Path, method: str, payload: dict[str, Any],
) -> None:
    """The fail-closed deny is signed back when the request's signature verified."""
    client = guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})
    session_id = str(uuid.uuid4())
    body = _post(client, _sign(make_request(method, payload, session_id=session_id)))
    assert "error" not in body, body
    result = body["result"]
    assert result["decision"] == "deny"
    assert result["signature"]["key_id"] == _KEY_ID
    assert result["signature"]["value"] == signature.compute_mac(body, _SECRET, session_id)


# ── An unverified signature is refused before the shape is read ─────────────


def _invalid_tool_call(session_id: str) -> dict[str, Any]:
    return make_request("steps/toolCallRequest", {"arguments": {}}, session_id=session_id)  # no ``tool``


def test_schema_invalid_step_under_an_unknown_key_id_is_an_unsigned_signature_error(tmp_path: Path) -> None:
    """The Guardian holds no secret for the key_id, so the refusal carries no signature."""
    client = guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})
    body = _post(client, _sign(_invalid_tool_call(str(uuid.uuid4())), key_id="unknown-key", secret=_SECRET))
    assert "result" not in body, body
    assert body["error"]["code"] == int(AcsErrorCode.SIGNATURE_INVALID)
    assert "signature" not in body["error"]


def test_schema_invalid_step_with_a_forged_mac_is_a_signed_signature_error(tmp_path: Path) -> None:
    """A forged MAC on a key_id the Guardian holds is refused, and the refusal is signed with the Guardian's secret."""
    client = guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})
    session_id = str(uuid.uuid4())
    body = _post(client, _sign(_invalid_tool_call(session_id), key_id=_KEY_ID, secret=b"not-the-guardians-secret"))
    assert "result" not in body, body
    assert body["error"]["code"] == int(AcsErrorCode.SIGNATURE_INVALID)
    assert body["error"]["signature"]["key_id"] == _KEY_ID
    assert body["error"]["signature"]["value"] == signature.compute_mac(body, _SECRET, session_id)


def test_schema_invalid_step_with_a_verified_signature_is_a_signed_invalid_request(tmp_path: Path) -> None:
    """A correctly signed but schema-invalid step is INVALID_REQUEST, signed like any response."""
    client = guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})
    session_id = str(uuid.uuid4())
    body = _post(client, _sign(_invalid_tool_call(session_id), key_id=_KEY_ID, secret=_SECRET))
    assert "result" not in body, body
    assert body["error"]["code"] == int(AcsErrorCode.INVALID_REQUEST)
    assert body["error"]["signature"]["value"] == signature.compute_mac(body, _SECRET, session_id)
