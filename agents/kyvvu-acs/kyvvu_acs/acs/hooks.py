# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS ``steps/*`` methods as data.

One table, ``HOOK_TABLE``, is the single source of truth for which hooks exist
and how the Guardian treats each. Decision-eligibility is not scattered across
branches in the server — it is a column here, with a test that the table names
exactly the 19 ``steps/*`` methods.

Eligibility values:

- ``decision_eligible`` — a content-bearing hook the Guardian evaluates and may
  ``deny`` (e.g. ``toolCallRequest``).
- ``not_decision_eligible`` — fires but the agent's action is already underway
  or cannot be prevented here; a block is recorded, never answered ``deny``
  (e.g. ``turnEnd``, ``postCompact``).
- ``audit_only`` — recorded for the chain but never evaluated for a verdict
  (e.g. ``sessionEnd``, ``subagentStop``, ``skillUnload``).

This table makes no decisions and reads no payload values; the payload
accessors are deliberately pure functions of the payload dict.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable


class Eligibility(str, Enum):
    """How the Guardian treats a hook when a decision would be produced."""

    DECISION_ELIGIBLE = "decision_eligible"
    NOT_DECISION_ELIGIBLE = "not_decision_eligible"
    AUDIT_ONLY = "audit_only"


class Lifecycle(str, Enum):
    """How a hook routes through the task lifecycle on the Kyvvu side.

    The guardian reads this instead of matching method names, so the one place
    that knows "sessionStart opens a task, toolCallResult settles a step" is
    this table.

    - ``start`` — opens (or continues) a task (``sessionStart``,
      ``subagentStart``).
    - ``end`` — closes a task (``sessionEnd``, ``subagentStop``).
    - ``result`` — records an after-the-fact completed step
      (``toolCallResult``, ``knowledgeRetrieval``, ``memoryContextRetrieval``).
    - ``step`` — an ordinary behaviour evaluated before it runs (everything
      else, including ``agentTrigger``, which opens the task instead when it is
      a non-message trigger arriving with no task open).
    """

    START = "start"
    END = "end"
    STEP = "step"
    RESULT = "result"


@dataclass(frozen=True)
class HookSpec:
    """One row of the hook table.

    Attributes:
        method: The full JSON-RPC method name.
        eligibility: Decision-eligibility class.
        content_bearing: Whether the hook writes a ContextEntry to the chain.
        lifecycle: How the hook routes through the task lifecycle.
        primary_accessor: Pulls the hook's most salient value from its payload
            (the tool name, the message content, …) for logging/diagnostics.
    """

    method: str
    eligibility: Eligibility
    content_bearing: bool
    lifecycle: Lifecycle
    primary_accessor: Callable[[dict[str, Any]], str]


def _tool_name(payload: dict[str, Any]) -> str:
    tool = payload.get("tool")
    return str(tool.get("name", "")) if isinstance(tool, dict) else ""


def _content(payload: dict[str, Any]) -> str:
    value = payload.get("content")
    return value if isinstance(value, str) else ""


def _reason(payload: dict[str, Any]) -> str:
    value = payload.get("reason")
    return value if isinstance(value, str) else ""


def _skill(payload: dict[str, Any]) -> str:
    skill = payload.get("skill")
    if isinstance(skill, dict):
        name = skill.get("name") or skill.get("id")
        return str(name) if name else ""
    return str(payload.get("skill_name") or payload.get("skill_id") or "")


def _trigger_type(payload: dict[str, Any]) -> str:
    value = payload.get("trigger_type")
    return value if isinstance(value, str) else ""


def _nothing(_payload: dict[str, Any]) -> str:
    return ""


_E = Eligibility
_L = Lifecycle

# The 19 steps/* hooks. Order is spec/lifecycle order; it is not significant.
# agentTrigger is a STEP: an inbound step.message. A non-message trigger with no
# task open is instead the guardian's evaluated task.start for that session.
_SPECS: tuple[HookSpec, ...] = (
    HookSpec("steps/sessionStart", _E.DECISION_ELIGIBLE, True, _L.START, _nothing),
    HookSpec("steps/sessionEnd", _E.AUDIT_ONLY, True, _L.END, _reason),
    HookSpec("steps/agentTrigger", _E.DECISION_ELIGIBLE, True, _L.STEP, _trigger_type),
    HookSpec("steps/turnStart", _E.AUDIT_ONLY, True, _L.STEP, _nothing),
    HookSpec("steps/turnEnd", _E.NOT_DECISION_ELIGIBLE, True, _L.STEP, _nothing),
    HookSpec("steps/userMessage", _E.DECISION_ELIGIBLE, True, _L.STEP, _content),
    HookSpec("steps/agentResponse", _E.DECISION_ELIGIBLE, True, _L.STEP, _content),
    HookSpec("steps/knowledgeRetrieval", _E.AUDIT_ONLY, True, _L.RESULT, _nothing),
    HookSpec("steps/memoryContextRetrieval", _E.AUDIT_ONLY, True, _L.RESULT, _nothing),
    HookSpec("steps/memoryStore", _E.DECISION_ELIGIBLE, True, _L.STEP, _nothing),
    HookSpec("steps/toolCallRequest", _E.DECISION_ELIGIBLE, True, _L.STEP, _tool_name),
    HookSpec("steps/toolCallResult", _E.AUDIT_ONLY, True, _L.RESULT, _tool_name),
    HookSpec("steps/preCompact", _E.DECISION_ELIGIBLE, True, _L.STEP, _nothing),
    HookSpec("steps/postCompact", _E.NOT_DECISION_ELIGIBLE, True, _L.STEP, _nothing),
    HookSpec("steps/subagentStart", _E.DECISION_ELIGIBLE, True, _L.START, _nothing),
    HookSpec("steps/subagentStop", _E.AUDIT_ONLY, True, _L.END, _nothing),
    HookSpec("steps/skillRegister", _E.DECISION_ELIGIBLE, True, _L.STEP, _skill),
    HookSpec("steps/skillLoad", _E.DECISION_ELIGIBLE, True, _L.STEP, _skill),
    HookSpec("steps/skillUnload", _E.AUDIT_ONLY, True, _L.STEP, _skill),
)

HOOK_TABLE: dict[str, HookSpec] = {spec.method: spec for spec in _SPECS}

# The canonical set of steps/* methods — the one place the count lives.
STEP_METHODS: frozenset[str] = frozenset(HOOK_TABLE)


def spec_for(method: str) -> HookSpec | None:
    """Return the :class:`HookSpec` for a method, or ``None`` if not a step."""
    return HOOK_TABLE.get(method)


def lifecycle_for(method_tail: str) -> Lifecycle:
    """Return the :class:`Lifecycle` for a ``steps/*`` method tail.

    The guardian imports this to route a hook through the task lifecycle
    without inspecting method names itself. A tail with no row (a wrapped
    ``protocols/MCP/*`` method) is an ordinary :attr:`Lifecycle.STEP`.

    Args:
        method_tail: The method without the ``steps/`` prefix.

    Returns:
        The hook's lifecycle, defaulting to ``STEP`` for an unknown tail.
    """
    spec = HOOK_TABLE.get(f"steps/{method_tail}")
    return spec.lifecycle if spec is not None else Lifecycle.STEP


def closed_session(method: str, session_id: str, payload: dict[str, Any]) -> str | None:
    """The session a hook closes, or ``None`` if it closes none.

    ``sessionEnd`` closes its own session. ``subagentStop`` arrives on the
    PARENT's session and closes the subagent it names. The guardian ends that
    session's task and the wire layer forgets its replay and chain state, both
    reading this one answer.

    Args:
        method: The full JSON-RPC method name.
        session_id: The envelope's ``metadata.session_id``.
        payload: The envelope's ``params.payload`` (schema-validated).

    Returns:
        The closed session id, or ``None`` for a hook that closes nothing.
    """
    if lifecycle_for(method.removeprefix("steps/")) is not Lifecycle.END:
        return None
    if method == "steps/subagentStop":
        return str(payload["subagent_session_id"])
    return session_id


def is_decision_eligible(method: str) -> bool:
    """Whether a hook may answer ``deny`` (vs. record-and-allow)."""
    spec = HOOK_TABLE.get(method)
    return spec is not None and spec.eligibility is Eligibility.DECISION_ELIGIBLE


# The wrapped-MCP namespace. Every ``protocols/MCP/*`` method is a hook the
# Guardian evaluates though it has no HookSpec row: it reaches the decider, may
# deny, and (hooks.md) follows the audit-chain rules, so it is content-bearing.
MCP_PREFIX = "protocols/MCP/"

# The whole MCP namespace as one ``methods_evaluated`` entry: the handshake
# reads a trailing ``*`` as "every method under this prefix".
MCP_NAMESPACE = MCP_PREFIX + "*"

_CONTENT_BEARING_PREFIXES = (MCP_PREFIX,)


def is_content_bearing(method: str) -> bool:
    """Whether a hook writes a ContextEntry to the audit chain.

    A ``steps/*`` method is content-bearing per its :class:`HookSpec`. A wrapped
    ``protocols/MCP/*`` method has no row but still follows the audit-chain
    rules (hooks.md), so it is content-bearing too — otherwise an evaluated MCP
    call would never get a ``chain_hash`` or a ContextEntry line.
    """
    spec = HOOK_TABLE.get(method)
    if spec is not None:
        return spec.content_bearing
    return method.startswith(_CONTENT_BEARING_PREFIXES)
