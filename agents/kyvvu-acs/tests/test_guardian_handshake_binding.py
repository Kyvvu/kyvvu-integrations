# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Real-stack handshake intersection and one-Guardian-one-agent binding.

Built via :func:`kyvvu_acs.cli.build_guardian`, so ``methods_evaluated`` on the
ServerHello is the REAL intersection the CLI computes
(:func:`kyvvu_acs.cli.guardian_methods_evaluated`) rather than a hand-passed
set — the decision-eligible ``steps/*`` methods that the mapper also maps,
intersected with the client's ``methods_implemented``. Agent binding is the
other end-to-end contract: a second envelope naming a different agent is refused
with ``SESSION_REFUSED -32000``.
"""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from kyvvu_acs.cli import guardian_methods_evaluated

from tests._support import (
    assert_valid_response,
    guardian_on_manifest,
    make_request,
    now_iso,
    tool_call_request,
)


def _post(client: TestClient, envelope: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/acs", json=envelope)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert_valid_response(body)
    return body


def test_handshake_methods_evaluated_is_the_real_intersection(tmp_path: Path) -> None:
    """ServerHello.methods_evaluated is the client's methods intersected with ours."""
    client = guardian_on_manifest(tmp_path)
    guardian_methods = guardian_methods_evaluated()
    assert "steps/toolCallRequest" in guardian_methods  # sanity on the real set.

    client_methods = ["steps/toolCallRequest", "steps/turnEnd", "steps/unknownFuture"]
    hello = {
        "jsonrpc": "2.0",
        "method": "handshake/hello",
        "id": "h1",
        "params": {
            "acs_version": "0.1.0",
            "request_id": str(uuid.uuid4()),
            "timestamp": now_iso(),
            "metadata": {"agent_id": "agent-1", "session_id": str(uuid.uuid4())},
            "payload": {
                "acs_versions_supported": ["0.1.0"],
                "methods_implemented": client_methods,
                "transports_supported": ["http"],
                "provenance_producer": "none",
            },
        },
    }
    result = _post(client, hello)["result"]
    assert result["negotiated_version"] == "0.1.0"
    evaluated = set(result["methods_evaluated"])
    # The intersection: only methods BOTH the client implements AND the Guardian
    # evaluates. turnEnd (not decision-eligible) and the unknown method drop out.
    assert evaluated == (set(client_methods) & guardian_methods)
    assert evaluated == {"steps/toolCallRequest"}


def test_second_agent_is_refused_session_refused(tmp_path: Path) -> None:
    """Once bound to an agent, an envelope for a different agent is refused -32000."""
    client = guardian_on_manifest(tmp_path, agent_id="agent-1")
    session = str(uuid.uuid4())

    first = make_request(
        "steps/toolCallRequest",
        tool_call_request("ls -la"),
        session_id=session,
        agent_id="agent-1",
    )
    assert _post(client, first)["result"]["decision"] == "allow"

    # A different agent on the same Guardian is refused. SESSION_REFUSED is a
    # §17.1 protocol error, so it is returned as a JSON-RPC error (-32000) in
    # either posture — the client decides what to do with it.
    intruder = make_request(
        "steps/toolCallRequest",
        tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()),
        agent_id="agent-2",
    )
    body = _post(client, intruder)
    assert "result" not in body
    assert body["error"]["code"] == -32000


def test_first_envelope_binds_the_agent(tmp_path: Path) -> None:
    """With no pinned agent, the first envelope's agent_id binds; a mismatch refuses."""
    client = guardian_on_manifest(tmp_path)  # agent_id="" -> binds on first.
    first = make_request(
        "steps/toolCallRequest",
        tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()),
        agent_id="bound-agent",
    )
    assert _post(client, first)["result"]["decision"] == "allow"

    mismatch = make_request(
        "steps/toolCallRequest",
        tool_call_request("ls -la"),
        session_id=str(uuid.uuid4()),
        agent_id="other-agent",
    )
    body = _post(client, mismatch)
    assert "result" not in body
    assert body["error"]["code"] == -32000
