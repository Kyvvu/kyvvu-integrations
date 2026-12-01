# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Shared test fixtures for the ACS wire layer.

Everything here uses a STUB decider — no ``kyvvu_engine``, no mapping — so the
wire layer is tested in isolation, which is the whole point of the boundary.
"""

from __future__ import annotations

import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

# The repository root, so the shared AAG checker imports as documented in
# docs/AAG-CONFORMANCE.md (`from conformance.aag import check_batches`).
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from kyvvu_acs.acs.config import WireConfig
from kyvvu_acs.acs.decider import AcsDecision, DecisionMetadata, Hook

# The spec §10 vector's secret and session id, reused across signature tests.
VECTOR_SECRET = bytes(range(0x20))
VECTOR_SESSION = "6b1f2c9e-4d7a-4e3b-8a51-9c0d2e7f1a36"
VECTOR_KEY_HEX = "80f0dc8c611279bfc2af2d5f374c5cb685888192ce1af5c3e0673d8fa748e8a4"  # gitleaks:allow


class StubDecider:
    """A decider that returns a fixed decision, recording every call.

    Attributes:
        fixed: The :class:`AcsDecision` returned for every call.
        calls: The :class:`Hook` objects seen, in order.
    """

    def __init__(self, fixed: AcsDecision | None = None) -> None:
        self.fixed = fixed or AcsDecision(
            decision="allow",
            reasoning="stub allow",
            metadata=DecisionMetadata(evaluator_version="stub-1"),
        )
        self.calls: list[Hook] = []

    def decide(self, hook: Hook) -> AcsDecision:
        self.calls.append(hook)
        return self.fixed


def now_iso() -> str:
    """A fresh ISO-8601 UTC timestamp inside any reasonable skew window."""
    return datetime.now(timezone.utc).isoformat()


def make_request(
    method: str,
    payload: dict[str, Any],
    *,
    session_id: str = VECTOR_SESSION,
    request_id: str | None = None,
    timestamp: str | None = None,
    nonce: str | None = None,
    agent_id: str = "agent-1",
    chain_hash: str | None = None,
    extra_params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a well-formed ACS request envelope for a hook."""
    metadata: dict[str, Any] = {"agent_id": agent_id, "session_id": session_id}
    if chain_hash is not None:
        metadata["session_state"] = {"chain_hash": chain_hash}
    params: dict[str, Any] = {
        "acs_version": "0.1.0",
        "request_id": request_id or str(uuid.uuid4()),
        "timestamp": timestamp or now_iso(),
        "metadata": metadata,
        "payload": payload,
    }
    if nonce is not None:
        params["nonce"] = nonce
    if extra_params:
        params.update(extra_params)
    return {"jsonrpc": "2.0", "method": method, "id": str(uuid.uuid4()), "params": params}


def wire_config(**overrides: Any) -> WireConfig:
    """A :class:`WireConfig` with test-friendly defaults (overridable)."""
    return WireConfig(**overrides)


@pytest.fixture
def stub() -> StubDecider:
    """A fresh stub decider (fixed allow)."""
    return StubDecider()


_PROVENANCE = {"provenance_id": "p1", "origin": "user_input"}

# A minimal VALID payload per steps/* method — enough to satisfy the hook
# schema's requireds. The envelope test accepts each and then mutilates it.
VALID_PAYLOADS: dict[str, dict[str, Any]] = {
    "steps/sessionStart": {},
    "steps/sessionEnd": {"reason": "completed"},
    "steps/agentTrigger": {"trigger_type": "user_message"},
    "steps/turnStart": {"turn_id": "t1", "triggered_by": "user_message"},
    "steps/turnEnd": {"turn_id": "t1", "outcome": "completed"},
    "steps/userMessage": {"content": [{"type": "text", "value": "hello"}]},
    "steps/agentResponse": {"content": [{"type": "text", "value": "hi there"}]},
    "steps/knowledgeRetrieval": {"query": {"value": "q"}, "results": [{"value": "r"}]},
    "steps/memoryContextRetrieval": {"results": [{"value": "m"}]},
    "steps/memoryStore": {"content": {"value": "remember this"}},
    "steps/toolCallRequest": {"tool": {"name": "Bash"}, "arguments": {"command": {"value": "ls -la"}}},
    "steps/toolCallResult": {
        "tool": {"name": "Bash"},
        "exit_status": "success",
        "outputs": [{"value": "ok"}],
    },
    "steps/preCompact": {"entries_to_compact": ["e1"], "triggered_by": "size_threshold"},
    "steps/postCompact": {
        "summary": {"value": "summary", "provenance": _PROVENANCE},
        "entries_compacted": ["e1"],
        "pre_compact_chain_hash": "a" * 64,
        "post_compact_chain_hash": "b" * 64,
    },
    "steps/subagentStart": {
        "subagent_session_id": "0f6e2b8c-3a1d-4c5e-9b7f-2d8a4e6c1b30",
        "parent_session_id": VECTOR_SESSION,
        "parent_step_id": "step-1",
        "intent_derivation": "inherit_full",
    },
    "steps/subagentStop": {"subagent_session_id": "0f6e2b8c-3a1d-4c5e-9b7f-2d8a4e6c1b30", "outcome": "completed"},
    "steps/skillRegister": {
        "skill_id": "sk-1",
        "definition": {"digest": {"algorithm": "sha-256", "value": "deadbeef"}},
        "declared_capabilities": ["filesystem.read"],
    },
    "steps/skillLoad": {
        "skill_id": "sk-1",
        "load_trigger": "user",
        "load_path": [{"skill_id": "sk-1"}],
        "digest": {"algorithm": "sha-256", "value": "deadbeef"},
    },
    "steps/skillUnload": {"skill_id": "sk-1", "reason": "session_end"},
}

# A payload that VIOLATES each schema (drops a required field or wrong type).
INVALID_PAYLOADS: dict[str, dict[str, Any]] = {
    "steps/sessionStart": {"policy_mode": "nonsense"},  # enum violation
    "steps/sessionEnd": {},  # missing reason
    "steps/agentTrigger": {},  # missing trigger_type
    "steps/turnStart": {"turn_id": "t1"},  # missing triggered_by
    "steps/turnEnd": {"turn_id": "t1"},  # missing outcome
    "steps/userMessage": {},  # missing content
    "steps/agentResponse": {},  # missing content
    "steps/knowledgeRetrieval": {"query": {"value": "q"}},  # missing results
    "steps/memoryContextRetrieval": {},  # missing results
    "steps/memoryStore": {},  # missing content
    "steps/toolCallRequest": {"arguments": {}},  # missing tool
    "steps/toolCallResult": {"tool": {"name": "Bash"}, "exit_status": "nope", "outputs": []},  # bad enum
    "steps/preCompact": {"entries_to_compact": ["e1"]},  # missing triggered_by
    "steps/postCompact": {"summary": {"value": "s", "provenance": _PROVENANCE}},  # missing hashes
    "steps/subagentStart": {"subagent_session_id": "0f6e2b8c-3a1d-4c5e-9b7f-2d8a4e6c1b30"},  # missing parents
    "steps/subagentStop": {"subagent_session_id": "0f6e2b8c-3a1d-4c5e-9b7f-2d8a4e6c1b30"},  # missing outcome
    "steps/skillRegister": {"skill_id": "sk-1"},  # missing definition
    "steps/skillLoad": {"skill_id": "sk-1"},  # missing load_trigger etc.
    "steps/skillUnload": {"skill_id": "sk-1"},  # missing reason
}
