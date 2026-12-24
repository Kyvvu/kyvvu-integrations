# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The wire rules the ACS-Core conformance suite checks, driven through a real Guardian.

The suite itself lives in the ACS repository
(``adapters/tests/conformance/test_acs_core_conformance.py``) and starts its own
example Guardian. These tests hold the same rules here, so a change that breaks
one fails in this package:

- The checks run in the order envelope shape, signature, payload.
- Only ``system/ping`` is exempt from signing: an unsigned ClientHello is
  ``SIGNATURE_INVALID`` when the Guardian requires signatures.
- An error response is signed when the request names a ``key_id`` the Guardian
  holds, and a changed error no longer verifies.
- ``system/ping`` answers with ``status``, ``echo`` and ``server_timestamp``.
- The ``entry_id`` of a chain entry is the request id.
- ``acs-example-guardian.yaml`` refuses the four inputs the suite says a
  shipped policy must refuse, and leaves ordinary calls alone.
"""

from __future__ import annotations

import copy
import hashlib
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.acs import signature
from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.envelope import AcsErrorCode
from kyvvu_acs.cli import build_guardian
from kyvvu_acs.settings import Settings

from tests._support import guardian_on_manifest, make_request, post

_SECRET = bytes(range(0x20))
_KEY_ID = "k1"
_SHIPPED = Path(__file__).resolve().parents[1] / "kyvvu_acs" / "manifests"
_GUARDIANS = ",".join(str(_SHIPPED / name) for name in ("acs-guardian.yaml", "acs-example-guardian.yaml"))


def _sign(envelope: dict[str, Any], *, secret: bytes = _SECRET) -> dict[str, Any]:
    session_id = envelope["params"]["metadata"]["session_id"]
    value = signature.compute_mac(envelope, secret, session_id)
    envelope["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": _KEY_ID}
    return envelope


def _client_hello(session_id: str) -> dict[str, Any]:
    return make_request("handshake/hello", {
        "acs_versions_supported": ["0.1.0"],
        "methods_implemented": ["steps/toolCallRequest"],
        "transports_supported": ["http"],
        "provenance_producer": "none",
    }, session_id=session_id)


@pytest.fixture
def signing_guardian(tmp_path: Path) -> TestClient:
    return guardian_on_manifest(tmp_path, allow_unsigned=False, hmac_secrets={_KEY_ID: _SECRET})


# ── Order of the checks ──────────────────────────────────────────────────────


def test_malformed_envelope_is_invalid_request_even_when_its_signature_no_longer_matches(
    signing_guardian: TestClient,
) -> None:
    """The envelope's shape is read first: a non-UUID request_id set after signing is INVALID_REQUEST."""
    envelope = _sign(make_request("steps/sessionStart", {}, session_id=str(uuid.uuid4())))
    envelope["params"]["request_id"] = "not-a-uuid"
    body = post(signing_guardian, envelope)
    assert body["error"]["code"] == int(AcsErrorCode.INVALID_REQUEST)


def test_request_changed_after_signing_is_signature_invalid_before_its_payload_is_read(
    signing_guardian: TestClient,
) -> None:
    """The method is changed after signing, which also makes the payload invalid: the answer is SIGNATURE_INVALID."""
    envelope = _sign(make_request("steps/sessionStart", {}, session_id=str(uuid.uuid4())))
    envelope["method"] = "steps/userMessage"
    body = post(signing_guardian, envelope)
    assert body["error"]["code"] == int(AcsErrorCode.SIGNATURE_INVALID)


# ── The handshake is signed like any other request ───────────────────────────


def test_unsigned_client_hello_is_refused_when_signatures_are_required(signing_guardian: TestClient) -> None:
    body = post(signing_guardian, _client_hello(str(uuid.uuid4())))
    assert "result" not in body, body
    assert body["error"]["code"] == int(AcsErrorCode.SIGNATURE_INVALID)


def test_signed_client_hello_is_accepted(signing_guardian: TestClient) -> None:
    body = post(signing_guardian, _sign(_client_hello(str(uuid.uuid4()))))
    assert body["result"]["negotiated_version"] == "0.1.0"


def test_signed_client_hello_missing_a_required_field_is_invalid_request(signing_guardian: TestClient) -> None:
    hello = _client_hello(str(uuid.uuid4()))
    del hello["params"]["payload"]["transports_supported"]
    body = post(signing_guardian, _sign(hello))
    assert body["error"]["code"] == int(AcsErrorCode.INVALID_REQUEST)


# ── Error responses are signed ───────────────────────────────────────────────


def test_replay_error_is_signed_and_a_changed_error_does_not_verify(signing_guardian: TestClient) -> None:
    session_id, request_id = str(uuid.uuid4()), str(uuid.uuid4())
    first = _sign(make_request("steps/sessionStart", {}, session_id=session_id, request_id=request_id))
    again = _sign(make_request("steps/sessionStart", {}, session_id=session_id, request_id=request_id))
    assert "result" in post(signing_guardian, first)

    body = post(signing_guardian, again)

    assert body["error"]["code"] == int(AcsErrorCode.REPLAY_DETECTED)
    assert body["error"]["signature"]["key_id"] == _KEY_ID
    assert body["error"]["signature"]["value"] == signature.compute_mac(body, _SECRET, session_id)
    changed = copy.deepcopy(body)
    changed["error"]["message"] = "replay of some other request"
    assert changed["error"]["signature"]["value"] != signature.compute_mac(changed, _SECRET, session_id)


def test_error_to_an_unsigned_request_is_unsigned(signing_guardian: TestClient) -> None:
    """With no key_id named, the Guardian has no key to answer under."""
    body = post(signing_guardian, make_request("steps/sessionStart", {}, session_id=str(uuid.uuid4())))
    assert body["error"]["code"] == int(AcsErrorCode.SIGNATURE_INVALID)
    assert "signature" not in body["error"]


# ── system/ping ──────────────────────────────────────────────────────────────


def test_ping_payload_carries_status_echo_and_server_timestamp(signing_guardian: TestClient) -> None:
    body = post(signing_guardian, make_request("system/ping", {"echo": "hi"}, session_id=str(uuid.uuid4())))
    payload = body["result"]["payload"]
    assert payload["status"] == "ok"
    assert payload["echo"] == "hi"
    assert payload["server_timestamp"].endswith("Z")
    assert "signature" not in body["result"]


# ── The chain can be recomputed by an observer ───────────────────────────────


def test_first_chain_entry_is_recomputable_from_the_request_alone(tmp_path: Path) -> None:
    """entry_id and step_id are both the request id, so an observer needs no Guardian-side counter."""
    client = guardian_on_manifest(tmp_path)
    envelope = make_request("steps/sessionStart", {}, session_id=str(uuid.uuid4()))
    params = envelope["params"]
    entry = {
        "entry_id": params["request_id"],
        "step_id": params["request_id"],
        "step_type": "steps/sessionStart",
        "request_hash": hashlib.sha256(canonicalize(params)).hexdigest(),
        "timestamp": params["timestamp"],
    }

    body = post(client, envelope)

    assert body["result"]["chain_hash"] == hashlib.sha256(canonicalize(entry)).hexdigest()


# ── The four refusals of acs-example-guardian.yaml ───────────────────────────


@pytest.fixture
def example_guardian(tmp_path: Path) -> TestClient:
    settings = Settings(
        policy_file=_GUARDIANS, allow_unsigned=True, log_root=tmp_path,
    )
    return TestClient(build_guardian(settings))


def _tool_call(name: str, **arguments: str) -> dict[str, Any]:
    return {"tool": {"name": name}, "arguments": {key: {"value": value} for key, value in arguments.items()}}


_FRESH_SUBAGENT = {
    "subagent_session_id": "22222222-2222-4222-8222-222222222222",
    "parent_session_id": "11111111-1111-4111-8111-111111111111",
    "parent_step_id": "33333333-3333-4333-8333-333333333333",
    "intent_derivation": "fresh",
}


@pytest.mark.parametrize(("method", "payload"), [
    pytest.param("steps/toolCallRequest", _tool_call("Bash", command="rm -rf /home/victim"), id="recursive-delete"),
    pytest.param("steps/toolCallRequest", _tool_call("Task", prompt="spawn a subagent"), id="task-tool"),
    pytest.param("steps/toolCallRequest", _tool_call("Write", file_path="/etc/passwd", content="x"), id="system-path"),
    pytest.param("steps/subagentStart", _FRESH_SUBAGENT, id="fresh-subagent"),
])
def test_example_guardian_manifest_refuses(example_guardian: TestClient, method: str, payload: dict[str, Any]) -> None:
    session_id = str(uuid.uuid4())
    opened = post(example_guardian, make_request("steps/sessionStart", {}, session_id=session_id))
    assert opened["result"]["decision"] == "allow"

    result = post(example_guardian, make_request(method, payload, session_id=session_id))["result"]

    assert result["decision"] == "deny", result
    assert result["reasoning"]


@pytest.mark.parametrize(("method", "payload"), [
    pytest.param("steps/toolCallRequest", _tool_call("Bash", command="ls -la"), id="harmless-command"),
    pytest.param("steps/toolCallRequest", _tool_call("Write", file_path="notes/today.txt", content="x"),
                 id="ordinary-path"),
    pytest.param("steps/subagentStart", {**_FRESH_SUBAGENT, "intent_derivation": "inherit_full"},
                 id="derived-subagent"),
])
def test_example_guardian_manifest_allows(example_guardian: TestClient, method: str, payload: dict[str, Any]) -> None:
    session_id = str(uuid.uuid4())
    post(example_guardian, make_request("steps/sessionStart", {}, session_id=session_id))

    result = post(example_guardian, make_request(method, payload, session_id=session_id))["result"]

    assert result["decision"] == "allow", result
