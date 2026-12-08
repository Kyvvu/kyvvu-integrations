# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The hook table: coverage and decision-eligibility."""

from __future__ import annotations

from kyvvu_acs.acs import schemas
from kyvvu_acs.acs.hooks import (
    HOOK_TABLE,
    STEP_METHODS,
    Eligibility,
    Lifecycle,
    is_content_bearing,
    is_decision_eligible,
    lifecycle_for,
    spec_for,
)

# The 19 steps/* methods ACS v0.1 defines.
_EXPECTED_STEPS = {
    "steps/sessionStart",
    "steps/sessionEnd",
    "steps/agentTrigger",
    "steps/turnStart",
    "steps/turnEnd",
    "steps/userMessage",
    "steps/agentResponse",
    "steps/knowledgeRetrieval",
    "steps/memoryContextRetrieval",
    "steps/memoryStore",
    "steps/toolCallRequest",
    "steps/toolCallResult",
    "steps/preCompact",
    "steps/postCompact",
    "steps/subagentStart",
    "steps/subagentStop",
    "steps/skillRegister",
    "steps/skillLoad",
    "steps/skillUnload",
}


def test_table_names_exactly_the_19_steps() -> None:
    """HOOK_TABLE covers exactly the 19 steps/* methods, no more, no fewer."""
    assert STEP_METHODS == frozenset(_EXPECTED_STEPS)
    assert len(HOOK_TABLE) == 19


def test_every_step_has_a_payload_schema() -> None:
    """Every step method in the table has a payload schema in schemas.py."""
    schema_methods = schemas.supported_methods()
    for method in STEP_METHODS:
        assert method in schema_methods


def test_eligibility_values_are_from_the_enum() -> None:
    """Every row carries a valid eligibility value."""
    for spec in HOOK_TABLE.values():
        assert isinstance(spec.eligibility, Eligibility)


def test_decision_eligible_helpers() -> None:
    """toolCallRequest is decision-eligible; toolCallResult is audit-only."""
    assert is_decision_eligible("steps/toolCallRequest")
    assert not is_decision_eligible("steps/toolCallResult")
    assert not is_decision_eligible("steps/turnEnd")
    assert not is_decision_eligible("steps/postCompact")
    # Content-bearing covers every step (they all write a ContextEntry).
    assert all(is_content_bearing(m) for m in STEP_METHODS)


def test_primary_accessor_pulls_value() -> None:
    """A spec's accessor reads the salient value from the payload."""
    spec = spec_for("steps/toolCallRequest")
    assert spec is not None
    assert spec.primary_accessor({"tool": {"name": "Bash"}}) == "Bash"
    msg = spec_for("steps/userMessage")
    assert msg is not None
    assert msg.primary_accessor({"content": "hi"}) == "hi"


def test_spec_for_unknown_is_none() -> None:
    """A non-step method has no spec."""
    assert spec_for("protocols/MCP/tools/call") is None
    assert spec_for("system/ping") is None


def test_lifecycle_column_routes_boundaries_and_results() -> None:
    """The lifecycle column names start/end/result; everything else is a step."""
    assert lifecycle_for("sessionStart") is Lifecycle.START
    assert lifecycle_for("subagentStart") is Lifecycle.START
    assert lifecycle_for("sessionEnd") is Lifecycle.END
    assert lifecycle_for("subagentStop") is Lifecycle.END
    assert lifecycle_for("toolCallResult") is Lifecycle.RESULT
    assert lifecycle_for("knowledgeRetrieval") is Lifecycle.RESULT
    assert lifecycle_for("memoryContextRetrieval") is Lifecycle.RESULT
    assert lifecycle_for("toolCallRequest") is Lifecycle.STEP
    assert lifecycle_for("agentTrigger") is Lifecycle.STEP
    # An unknown tail (a wrapped MCP method) defaults to STEP.
    assert lifecycle_for("tools/call") is Lifecycle.STEP


def test_every_step_has_a_lifecycle() -> None:
    """Every row carries a Lifecycle value."""
    for spec in HOOK_TABLE.values():
        assert isinstance(spec.lifecycle, Lifecycle)
