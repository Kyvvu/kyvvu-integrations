"""Claude renders every row of the shared agent decision contract."""

from types import SimpleNamespace

import pytest
from kyvvu_engine import PolicyResult

from kyvvu_claude.config import Config
from kyvvu_claude.serve_hooks import _verdict_response


@pytest.mark.parametrize("severity", ["low", "medium", "high"])
@pytest.mark.parametrize(
    ("action", "rules", "expected"),
    [
        ("allow", [], "allow"),
        ("warn", ["tool_allowlist"], "ask"),
        ("block", ["step_requires_gate"], "ask"),
        ("block", ["step_requires_gate", "tool_allowlist"], "deny"),
        ("block", [], "deny"),
    ],
)
def test_decision_table(action, rules, expected, severity, tmp_path):
    result = SimpleNamespace(
        action=action,
        risk_score=0.5,
        policies=[
            PolicyResult(policy_id=i, name=rule, rule_type=rule, severity=severity, violated=True).model_dump()
            for i, rule in enumerate(rules)
        ],
    )
    response = _verdict_response(Config(enforce=True), result, tmp_path)
    assert response.get("hookSpecificOutput", {}).get("permissionDecision", "allow") == expected
