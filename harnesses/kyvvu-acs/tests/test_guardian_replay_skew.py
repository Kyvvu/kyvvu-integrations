# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Real-stack replay + skew rejection, exercised with SIGNED, nonced envelopes.

The reference shim is unsigned and nonce-less, so a shim-shaped envelope never
carries a ``nonce`` for the replay guard to key on. To exercise the replay
machinery for real, these tests construct SIGNED envelopes WITH nonces using
:mod:`kyvvu_acs.acs.signature` against a configured ``KV_ACS_HMAC_SECRETS``
secret — the spec 10 vector secret — so the signed path, the nonce dedup and
the skew window are all genuinely driven.

``REPLAY_DETECTED`` and ``TIMESTAMP_OUT_OF_WINDOW`` are §17.1 protocol errors,
so they are returned as JSON-RPC errors (``-32005`` / ``-32006``) REGARDLESS of
posture — the client's ``on_decision_failure`` handler decides what to do with
them. Both postures are asserted to prove the error is not folded into a deny
in either.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from kyvvu_acs.acs import signature
from kyvvu_acs.cli import build_guardian
from kyvvu_acs.settings import OnDecisionFailure, Settings

from tests._support import (
    ACS_GUARDIAN_MANIFEST,
    assert_valid_response,
    make_request,
    now_iso,
    tool_call_request,
)

# The spec 10 vector secret and a key id to name it.
_SECRET = bytes(range(0x20))
_KEY_ID = "k1"


def _signed_guardian(
    tmp_path: Path, *, posture: OnDecisionFailure = "deny"
) -> TestClient:
    """A real-stack Guardian requiring signatures, with the vector secret loaded."""
    settings = Settings(
        policy_file=str(ACS_GUARDIAN_MANIFEST),
        allow_unsigned=False,
        hmac_secrets={_KEY_ID: _SECRET},
        log_root=tmp_path,
        on_decision_failure=posture,
    )
    return TestClient(build_guardian(settings))


def _signed(
    session: str,
    *,
    request_id: str | None = None,
    nonce: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Build a signed, nonced toolCallRequest for a benign command."""
    env = make_request(
        "steps/toolCallRequest",
        tool_call_request("ls -la"),
        session_id=session,
        request_id=request_id,
        nonce=nonce or str(uuid.uuid4()),
        timestamp=timestamp,
    )
    value = signature.compute_mac(env, _SECRET, session)
    env["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": _KEY_ID}
    return env


def _post(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/acs", json=envelope)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert_valid_response(body)
    return body


def test_signed_fresh_is_allowed_and_response_is_signed(tmp_path: Path) -> None:
    """A fresh signed, nonced envelope is accepted and the response is signed back."""
    client = _signed_guardian(tmp_path)
    session = str(uuid.uuid4())
    result = _post(client, _signed(session))["result"]
    assert result["decision"] == "allow"
    assert result["signature"]["key_id"] == _KEY_ID


def test_duplicate_request_id_error_default_posture(tmp_path: Path) -> None:
    """A replayed request_id is REPLAY_DETECTED -32005 under the default posture."""
    client = _signed_guardian(tmp_path)
    session = str(uuid.uuid4())
    request_id = str(uuid.uuid4())
    assert _post(client, _signed(session, request_id=request_id))["result"]["decision"] == "allow"
    replay = _post(client, _signed(session, request_id=request_id))
    assert "result" not in replay
    assert replay["error"]["code"] == -32005


def test_duplicate_nonce_error_default_posture(tmp_path: Path) -> None:
    """A replayed nonce is REPLAY_DETECTED -32005 under the default posture."""
    client = _signed_guardian(tmp_path)
    session = str(uuid.uuid4())
    nonce = str(uuid.uuid4())
    assert _post(client, _signed(session, nonce=nonce))["result"]["decision"] == "allow"
    replay = _post(client, _signed(session, nonce=nonce))
    assert "result" not in replay
    assert replay["error"]["code"] == -32005


def test_timestamp_out_of_window_error_default_posture(tmp_path: Path) -> None:
    """A stale timestamp is TIMESTAMP_OUT_OF_WINDOW -32006 under the default posture."""
    client = _signed_guardian(tmp_path)
    session = str(uuid.uuid4())
    stale = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    body = _post(client, _signed(session, timestamp=stale))
    assert "result" not in body
    assert body["error"]["code"] == -32006


def test_duplicate_request_id_raw_error_proceed_posture(tmp_path: Path) -> None:
    """Under 'proceed', a replayed request_id surfaces as REPLAY_DETECTED -32005."""
    client = _signed_guardian(tmp_path, posture="proceed")
    session = str(uuid.uuid4())
    request_id = str(uuid.uuid4())
    _post(client, _signed(session, request_id=request_id))
    body = _post(client, _signed(session, request_id=request_id))
    assert body["error"]["code"] == -32005


def test_duplicate_nonce_raw_error_proceed_posture(tmp_path: Path) -> None:
    """Under 'proceed', a replayed nonce surfaces as REPLAY_DETECTED -32005."""
    client = _signed_guardian(tmp_path, posture="proceed")
    session = str(uuid.uuid4())
    nonce = str(uuid.uuid4())
    _post(client, _signed(session, nonce=nonce))
    body = _post(client, _signed(session, nonce=nonce))
    assert body["error"]["code"] == -32005


def test_timestamp_out_of_window_raw_error_proceed_posture(tmp_path: Path) -> None:
    """Under 'proceed', a stale timestamp surfaces as TIMESTAMP_OUT_OF_WINDOW -32006."""
    client = _signed_guardian(tmp_path, posture="proceed")
    session = str(uuid.uuid4())
    stale = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    body = _post(client, _signed(session, timestamp=stale))
    assert body["error"]["code"] == -32006


def test_fresh_timestamp_within_window_passes(tmp_path: Path) -> None:
    """A control: an explicit fresh timestamp is inside the window and passes."""
    client = _signed_guardian(tmp_path)
    session = str(uuid.uuid4())
    result = _post(client, _signed(session, timestamp=now_iso()))["result"]
    assert result["decision"] == "allow"
