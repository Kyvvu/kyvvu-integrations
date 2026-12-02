# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""End-to-end server tests against create_app with the stub decider."""

from __future__ import annotations

import hashlib
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from kyvvu_acs.acs import signature
from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.server import create_app
from kyvvu_acs.acs.decider import AcsDecision, DecisionMetadata

from tests.conftest import (
    VALID_PAYLOADS,
    VECTOR_SECRET,
    VECTOR_SESSION,
    StubDecider,
    make_request,
    wire_config,
)


@pytest.fixture
def client(tmp_path: Path, stub: StubDecider) -> TestClient:
    settings = wire_config(allow_unsigned=True, log_root=tmp_path)
    return TestClient(create_app(stub, settings))


def _post(client: TestClient, env: dict[str, object]) -> dict[str, object]:
    response = client.post("/acs", json=env)
    assert response.status_code == 200
    return response.json()


def test_health(client: TestClient) -> None:
    """GET /health answers like kyvvu serve."""
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_handshake(tmp_path: Path, stub: StubDecider) -> None:
    """handshake/hello returns a ServerHello with the intersection."""
    settings = wire_config(allow_unsigned=True, log_root=tmp_path)
    app = create_app(stub, settings, methods_evaluated={"steps/toolCallRequest", "steps/userMessage"})
    client = TestClient(app)
    hello_req = {
        "jsonrpc": "2.0",
        "method": "handshake/hello",
        "id": "h1",
        "params": {
            "acs_version": "0.1.0",
            "request_id": str(uuid.uuid4()),
            "timestamp": "2026-01-01T00:00:00Z",
            "metadata": {"agent_id": "a", "session_id": VECTOR_SESSION},
            "payload": {
                "acs_versions_supported": ["0.1.0"],
                "methods_implemented": ["steps/toolCallRequest", "steps/turnEnd"],
                "transports_supported": ["http"],
                "provenance_producer": "none",
            },
        },
    }
    body = _post(client, hello_req)
    assert body["result"]["methods_evaluated"] == ["steps/toolCallRequest"]
    assert body["result"]["negotiated_version"] == "0.1.0"


def test_allow_decision_renders_and_advances_chain(client: TestClient, stub: StubDecider) -> None:
    """A toolCallRequest is passed to the decider and the chain advances."""
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    body = _post(client, env)
    result = body["result"]
    assert result["decision"] == "allow"
    assert result["type"] == "final"
    assert len(result["chain_hash"]) == 64
    assert stub.calls and stub.calls[0].method == "steps/toolCallRequest"


def test_deny_decision(tmp_path: Path) -> None:
    """A decider that denies yields a deny with reasoning and reason_codes."""
    decider = StubDecider(
        AcsDecision(
            decision="deny",
            reasoning="blocked: rm -rf /",
            reason_codes=["kyvvu_block"],
            policy_references=[{"policy_id": "p1", "policy_name": "no-rm", "rule_id": "field_matches_regex"}],
            metadata=DecisionMetadata(evaluator_version="e-1"),
        )
    )
    client = TestClient(create_app(decider, wire_config(allow_unsigned=True, log_root=tmp_path)))
    payload = {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "rm -rf /"}}}
    env = make_request("steps/toolCallRequest", payload)
    result = _post(client, env)["result"]
    assert result["decision"] == "deny"
    assert result["reasoning"] == "blocked: rm -rf /"
    assert result["reason_codes"] == ["kyvvu_block"]
    assert result["policy_references"][0]["policy_id"] == "p1"


def test_invalid_envelope_is_deny_not_error(client: TestClient) -> None:
    """An invalid steps/* envelope answers deny with envelope_invalid, not an error."""
    env = make_request("steps/toolCallRequest", {"arguments": {}})  # missing tool
    body = _post(client, env)
    assert "error" not in body
    assert body["result"]["decision"] == "deny"
    assert body["result"]["reason_codes"] == ["envelope_invalid"]


def test_agbom_not_negotiated(client: TestClient) -> None:
    """agbom/* answers CAPABILITY_NOT_NEGOTIATED."""
    env = make_request("agbom/snapshot", {})
    body = _post(client, env)
    assert body["error"]["code"] == -32003


def test_a2a_not_negotiated(client: TestClient) -> None:
    """protocols/A2A/* answers CAPABILITY_NOT_NEGOTIATED."""
    env = make_request("protocols/A2A/message/send", {})
    body = _post(client, env)
    assert body["error"]["code"] == -32003


def test_system_ping_always_allows(client: TestClient) -> None:
    """system/ping allows regardless of signature/session, and echoes."""
    env = make_request("system/ping", {"echo": "pong"})
    result = _post(client, env)["result"]
    assert result["decision"] == "allow"
    assert result["payload"]["echo"] == "pong"


def test_session_opened_on_first_hook(client: TestClient) -> None:
    """A first hook with no prior sessionStart still works (chain opens fresh)."""
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"], session_id=str(uuid.uuid4()))
    result = _post(client, env)["result"]
    assert result["decision"] == "allow"
    assert len(result["chain_hash"]) == 64


def test_not_decision_eligible_never_denies(tmp_path: Path) -> None:
    """A deny from the decider on a not-decision-eligible hook is downgraded."""
    decider = StubDecider(AcsDecision(decision="deny", reasoning="would block", reason_codes=["kyvvu_block"]))
    client = TestClient(create_app(decider, wire_config(allow_unsigned=True, log_root=tmp_path)))
    env = make_request("steps/turnEnd", VALID_PAYLOADS["steps/turnEnd"])
    result = _post(client, env)["result"]
    assert result["decision"] == "allow"
    assert "kyvvu_block_not_applicable" in result["reason_codes"]


def test_parse_error_is_well_formed_json(client: TestClient) -> None:
    """A non-JSON body returns a JSON-RPC parse error, never an HTML 500 page."""
    response = client.post("/acs", content=b"not json", headers={"content-type": "application/json"})
    assert response.status_code == 200
    body = response.json()
    assert body["error"]["code"] == -32700


def test_replay_rejected_over_the_wire(client: TestClient) -> None:
    """A replayed request_id is a JSON-RPC error (§17.1), in any posture."""
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    _post(client, env)
    # Re-post the identical envelope: same request_id, same session.
    body = _post(client, env)
    # REPLAY_DETECTED is a protocol error returned as a JSON-RPC error
    # regardless of posture (not folded into a deny). -32005.
    assert "result" not in body
    assert body["error"]["code"] == -32005


def test_chain_hash_sequence_matches_independent_walk(client: TestClient) -> None:
    """Across a multi-hook session the server's chain_hash sequence is reproducible."""
    session = str(uuid.uuid4())
    heads: list[str] = []
    envelopes: list[dict[str, object]] = []
    for content in ("one", "two", "three"):
        env = make_request("steps/userMessage", {"content": [{"type": "text", "value": content}]}, session_id=session)
        envelopes.append(env)
        result = _post(client, env)["result"]
        heads.append(result["chain_hash"])

    # Recompute independently from the §8.2 formula.
    prev = b""
    for index, (env, head) in enumerate(zip(envelopes, heads)):
        params = env["params"]
        req_hash = hashlib.sha256(canonicalize(params)).hexdigest()
        content = {
            "entry_id": f"{session}:{index}",
            "step_id": params["request_id"],
            "step_type": "steps/userMessage",
            "request_hash": req_hash,
            "timestamp": params["timestamp"],
        }
        recomputed = hashlib.sha256(canonicalize(content) + prev).hexdigest()
        assert recomputed == head
        prev = bytes.fromhex(head)


def test_mcp_call_is_content_bearing(tmp_path: Path, stub: StubDecider) -> None:
    """A protocols/MCP/* call gets a chain_hash and a ContextEntry line.

    hooks.md says wrapped MCP methods follow the audit-chain rules; the server
    must treat protocols/MCP/* as content-bearing even though it has no HookSpec
    row — otherwise an evaluated MCP call would never advance the chain.
    """
    client = TestClient(create_app(stub, wire_config(allow_unsigned=True, log_root=tmp_path)))
    env = make_request(
        "protocols/MCP/tools/call",
        {"method": "tools/call", "tool": {"name": "create_page"}, "server": "notion"},
    )
    result = _post(client, env)["result"]
    assert result["decision"] == "allow"
    assert len(result["chain_hash"]) == 64
    # The MCP call wrote a ContextEntry line to session-context.jsonl.
    context_log = tmp_path / ".acs" / "session-context.jsonl"
    assert context_log.is_file()
    lines = context_log.read_text(encoding="utf-8").splitlines()
    assert any('"protocols/MCP/tools/call"' in line for line in lines)


def test_envelope_log_written(tmp_path: Path, stub: StubDecider) -> None:
    """The .acs log files are written with the exact names."""
    client = TestClient(create_app(stub, wire_config(allow_unsigned=True, log_root=tmp_path)))
    env = make_request("steps/userMessage", VALID_PAYLOADS["steps/userMessage"])
    _post(client, env)
    assert (tmp_path / ".acs" / "envelopes.jsonl").is_file()
    assert (tmp_path / ".acs" / "session-context.jsonl").is_file()


def test_unsigned_rejected_when_signatures_required(tmp_path: Path, stub: StubDecider) -> None:
    """With signatures required, an unsigned hook is a SIGNATURE_INVALID error.

    SIGNATURE_INVALID is a §17.1 protocol error, returned as a JSON-RPC error
    (-32004) regardless of posture — not folded into a deny.
    """
    config = wire_config(allow_unsigned=False, log_root=tmp_path, hmac_secrets={"k": b"x"})
    client = TestClient(create_app(stub, config))
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    body = _post(client, env)
    assert "result" not in body
    assert body["error"]["code"] == -32004


def test_allow_unsigned_signs_nothing_back(client: TestClient) -> None:
    """Under --allow-unsigned an unsigned request gets an unsigned response."""
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    result = _post(client, env)["result"]
    assert "signature" not in result


def test_signed_request_gets_signed_response(tmp_path: Path, stub: StubDecider) -> None:
    """A signed request yields a response signed with the same key, verifiable."""
    secrets = {"k1": VECTOR_SECRET}
    client = TestClient(create_app(stub, wire_config(allow_unsigned=False, log_root=tmp_path, hmac_secrets=secrets)))
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"], session_id=VECTOR_SESSION)
    value = signature.compute_mac(env, VECTOR_SECRET, VECTOR_SESSION)
    env["params"]["signature"] = {"algorithm": "HMAC-SHA256", "value": value, "key_id": "k1"}
    body = _post(client, env)
    assert "signature" in body["result"]
    # The response signature verifies: recompute over the result sans signature.
    returned = body["result"]["signature"]["value"]
    result_without_sig = {k: v for k, v in body["result"].items() if k != "signature"}
    response_without_sig = {"jsonrpc": "2.0", "id": body["id"], "result": result_without_sig}
    expected = signature.compute_mac(response_without_sig, VECTOR_SECRET, VECTOR_SESSION)
    assert returned == expected


def _ask_decider() -> StubDecider:
    """A stub that always answers ``ask`` with valid ask_details."""
    from kyvvu_acs.acs.decider import AskDetails

    return StubDecider(
        AcsDecision(
            decision="ask",
            reasoning="approval required",
            reason_codes=["kyvvu_gate_required"],
            ask_details=AskDetails(
                approver={"type": "human", "id": "harness"},
                question="approve?",
                timeout_seconds=300,
            ),
        )
    )


def test_ask_passes_through_when_approver_capable(tmp_path: Path) -> None:
    """With --ask (approver_capable), an ask from the decider reaches the wire."""
    client = TestClient(create_app(
        _ask_decider(), wire_config(allow_unsigned=True, log_root=tmp_path, approver_capable=True),
    ))
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    result = _post(client, env)["result"]
    assert result["decision"] == "ask"
    assert result["ask_details"]["approver"]["type"] == "human"


def test_ask_substituted_for_deny_when_not_approver_capable(tmp_path: Path) -> None:
    """Without --ask, the wire layer substitutes deny (approver_unavailable, §9.2)."""
    client = TestClient(create_app(
        _ask_decider(), wire_config(allow_unsigned=True, log_root=tmp_path, approver_capable=False),
    ))
    env = make_request("steps/toolCallRequest", VALID_PAYLOADS["steps/toolCallRequest"])
    result = _post(client, env)["result"]
    assert result["decision"] == "deny"
    assert result["reason_codes"] == ["approver_unavailable"]
    # The substitution is recorded in the envelope log (§9.2 requires it).
    log = (tmp_path / ".acs" / "envelopes.jsonl").read_text()
    assert "substitution" in log


def test_handshake_advertises_approver_when_capable(tmp_path: Path, stub: StubDecider) -> None:
    """A --ask Guardian advertises a human approver in the ServerHello."""
    app = create_app(
        stub, wire_config(allow_unsigned=True, log_root=tmp_path, approver_capable=True),
        methods_evaluated={"steps/toolCallRequest"},
    )
    client = TestClient(app)
    hello = make_request("handshake/hello", {
        "acs_versions_supported": ["0.1.0"],
        "methods_implemented": ["steps/toolCallRequest"],
        "transports_supported": ["http"],
        "provenance_producer": "none",
    })
    result = _post(client, hello)["result"]
    assert result["approver_types_supported"] == ["human"]


@pytest.mark.parametrize('failure', ['budget', 'value'])
@pytest.mark.parametrize('mode', ['deny', 'proceed'])
def test_mapping_budget_error_always_returns_deny(tmp_path, mode, monkeypatch, failure):
    from unittest.mock import MagicMock
    from kyvvu_acs.guardian import KyvvuGuardian
    from kyvvu_templates import limits

    runner = MagicMock()
    runner.is_task_closed.return_value = False
    guardian = KyvvuGuardian(runner)
    client = TestClient(create_app(guardian, wire_config(
        allow_unsigned=True, log_root=tmp_path, on_decision_failure=mode,
    )))
    if failure == 'budget':
        monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
        monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
    else:
        from kyvvu_templates import BehaviorTemplate
        guardian._template = BehaviorTemplate({'format_version': 2, 'context': {
            'parsed': {'$expr': 'int(raw["payload"]["tool"]["name"])'},
        }, 'rules': [{'id': 'exec', 'match': {}, 'behavior': {'kind': 'step.exec'}}]})
    response = _post(client, make_request('steps/toolCallRequest', VALID_PAYLOADS['steps/toolCallRequest']))
    assert response['result']['decision'] == 'deny'
    assert response['result']['reason_codes'] == ['mapping_error']
    runner.evaluate.assert_not_called()
