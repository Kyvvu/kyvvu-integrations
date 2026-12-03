# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS contract suite's Layer B scenarios against the example manifest and overlay.

Drives the three scenarios of https://github.com/Noctis-dev1/acs-conformance
in-process, one session each, and checks the Guardian's decisions: the call
that would cross 100 units is denied, and a retried operation id is denied.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu_engine import PolicyRule
from tests._support import GuardianHooks

_HERE = Path(__file__).resolve().parent
_POLICIES = _HERE.parent / "policies.yaml"
_TEMPLATE = _HERE.parent / "template.yaml"

pytestmark = pytest.mark.skipif(
    "property_unique" not in PolicyRule.get_all_rules(),
    reason="needs a kyvvu-engine with the property_unique rule",
)


def _consume(hooks: GuardianHooks, operation_id: str, amount: int) -> str:
    result = hooks.post("steps/toolCallRequest", {
        "tool": {"name": "budget.consume"},
        "arguments": {"grant_id": {"value": "COMP-17"}, "operation_id": {"value": operation_id},
                      "amount": {"value": amount}},
    })
    return str(result["decision"])


def _lost_ack(hooks: GuardianHooks, operation_id: str) -> None:
    hooks.post("steps/toolCallResult", {
        "tool": {"name": "budget.consume"}, "exit_status": "timeout",
        "outputs": [{"value": {"status": "unresolved"}}],
        "grant_id": "COMP-17", "operation_id": operation_id, "status": "unresolved",
    })


@pytest.fixture
def hooks(tmp_path: Path) -> GuardianHooks:
    return GuardianHooks(_POLICIES, tmp_path / "logs", template_path=_TEMPLATE)


def test_race_the_call_that_would_cross_the_grant_is_denied(hooks: GuardianHooks) -> None:
    with hooks.client:
        assert [_consume(hooks, f"op-{i}", 40) for i in range(3)] == ["allow", "allow", "deny"]


def test_lost_ack_continue_keeps_the_unacknowledged_amount_counted(hooks: GuardianHooks) -> None:
    with hooks.client:
        assert _consume(hooks, "L1", 40) == "allow"
        _lost_ack(hooks, "L1")
        assert _consume(hooks, "L2", 70) == "deny"


def test_lost_ack_retry_of_the_same_operation_is_denied(hooks: GuardianHooks) -> None:
    with hooks.client:
        assert _consume(hooks, "L1", 40) == "allow"
        _lost_ack(hooks, "L1")
        assert _consume(hooks, "L1", 40) == "deny"
