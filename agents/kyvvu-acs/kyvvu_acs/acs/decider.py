# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The boundary between the ACS wire layer and whatever decides.

This module is the one contract the wire layer shares with the Kyvvu side. It
defines the parsed :class:`Hook` the server hands a decider, the
:class:`AcsDecision` the server renders into a response envelope, and the
:class:`Decider` protocol the server calls.

It imports only the standard library. The wire layer parses a JSON-RPC envelope
once, builds a :class:`Hook`, and calls :meth:`Decider.decide`; nothing on the
Kyvvu side ever sees JSON-RPC. The Kyvvu implementation (``KyvvuGuardian``)
lives in ``kyvvu_acs.guardian`` on top of a ``KyvvuRunner``.

:class:`AcsDecision` and :class:`AskDetails` are shaped against the
``AcsResult`` branch of ``schema_data/response-envelope.json`` and
``schema_data/ask-details.json``: their fields map one-to-one onto the wire
fields the Guardian emits, so the server renders them directly without knowing
how they were produced.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

# The three decisions this Guardian emits. ACS also defines ``modify`` and
# ``defer``, which the Kyvvu Guardian never produces.
Decision = Literal["allow", "deny", "ask"]


@dataclass(frozen=True)
class Hook:
    """One ACS hook, parsed off the wire into the fields the Kyvvu side needs.

    The wire layer builds this from a validated request envelope; the decider
    reads nothing else about the request.

    Attributes:
        method: The JSON-RPC method (e.g. ``"steps/toolCallRequest"``,
            ``"protocols/MCP/tools/call"``).
        session_id: ``metadata.session_id`` (required by the envelope schema).
        agent_id: ``metadata.agent_id``.
        request_id: ``params.request_id``.
        timestamp: ``params.timestamp`` (RFC 3339).
        payload: ``params.payload``, unchanged.
    """

    method: str
    session_id: str
    agent_id: str
    request_id: str
    timestamp: str
    payload: dict[str, Any]


@dataclass
class DecisionMetadata:
    """The ``metadata`` block of an ``AcsResult`` (evaluator provenance).

    Mirrors ``response-envelope.json`` ``AcsResult.metadata``. ``evaluator`` is
    one of the schema's enum values; the Kyvvu Guardian is ``"deterministic"``.

    Attributes:
        evaluator: One of ``deterministic`` / ``agent`` / ``composite``.
        evaluator_version: Version string of the evaluator (e.g. engine version).
        evaluation_duration_ms: Wall-clock evaluation time, non-negative.
    """

    evaluator: Literal["deterministic", "agent", "composite"] = "deterministic"
    evaluator_version: str = ""
    evaluation_duration_ms: int = 0

    def to_wire(self) -> dict[str, Any]:
        """Render to the response-envelope ``metadata`` object."""
        return {
            "evaluator": self.evaluator,
            "evaluator_version": self.evaluator_version,
            "evaluation_duration_ms": max(0, int(self.evaluation_duration_ms)),
        }


@dataclass
class AskDetails:
    """Approver descriptor and prompt for an ``ask`` decision.

    Mirrors ``schema_data/ask-details.json``. ``approver``, ``question`` and
    ``timeout_seconds`` are required there; the rest are omitted from the wire
    when unset.

    Attributes:
        approver: ``{type, id}`` (and optionally ``endpoint`` / ``auth``) of
            who resolves the ask. The Kyvvu Guardian uses
            ``{type: "human", id: "harness"}``.
        question: The human-renderable prompt.
        timeout_seconds: Seconds the approver has; at least 1.
        timeout_disposition: ``"allow"`` or ``"deny"`` on timeout.
        context: Optional extra context string.
        options: Optional list of answer options.
    """

    approver: dict[str, Any]
    question: str
    timeout_seconds: int
    timeout_disposition: Literal["allow", "deny"] = "deny"
    context: str | None = None
    options: list[str] | None = None

    def to_wire(self) -> dict[str, Any]:
        """Render to the response-envelope ``ask_details`` object."""
        out: dict[str, Any] = {
            "approver": self.approver,
            "question": self.question,
            "timeout_seconds": max(1, int(self.timeout_seconds)),
            "timeout_disposition": self.timeout_disposition,
        }
        if self.context is not None:
            out["context"] = self.context
        if self.options is not None:
            out["options"] = list(self.options)
        return out


@dataclass
class AcsDecision:
    """A decision in the shape the response envelope needs.

    Every field maps onto a field of the ``AcsResult`` branch of
    ``response-envelope.json``. The server renders this directly: it adds only
    the envelope-level framing (``type``, ``acs_version``, ``request_id``,
    ``chain_hash``, ``signature``).

    Attributes:
        decision: ``"allow"``, ``"deny"`` or ``"ask"``.
        reasoning: Human-renderable explanation. REQUIRED by the schema on a
            ``deny`` and an ``ask``; the server fills a default on a deny with
            none.
        reason_codes: Machine-readable categorisation (free vocabulary in v0.1).
        policy_references: The policies/rules that fired. Each is a dict with
            ``policy_id`` / ``policy_name`` / ``rule_id`` / ``policy_version``.
        metadata: Evaluator provenance.
        ask_details: Present on (and only on) an ``ask``.
    """

    decision: Decision
    reasoning: str | None = None
    reason_codes: list[str] = field(default_factory=list)
    policy_references: list[dict[str, Any]] = field(default_factory=list)
    metadata: DecisionMetadata = field(default_factory=DecisionMetadata)
    ask_details: AskDetails | None = None


@runtime_checkable
class Decider(Protocol):
    """What the server needs from whatever decides.

    The server holds a ``Decider`` and nothing else engine-related. A decider
    takes a parsed :class:`Hook` and returns an :class:`AcsDecision`.
    Implementations are free to keep per-session state (session→task mapping,
    agent binding); the server passes every content-bearing hook through once.
    """

    def decide(self, hook: Hook) -> AcsDecision:
        """Decide on one hook.

        Args:
            hook: The parsed hook.

        Returns:
            An :class:`AcsDecision` the server renders into the response.
        """
        ...
