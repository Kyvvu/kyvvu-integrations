"""ACS renders every row of the shared harness decision contract."""

from datetime import datetime, timezone
from unittest.mock import Mock

import pytest
from kyvvu_engine import Action, EvalResult, KyvvuBlockedError, PolicyResult

from kyvvu_acs.acs.decider import Hook
from kyvvu_acs.guardian import KyvvuGuardian

@pytest.mark.parametrize("severity", ["low", "medium", "high"])
@pytest.mark.parametrize(
    ("action", "rules", "expected"),
    [
        ("allow", [], "allow"),
        ("warn", ["tool_allowlist"], "allow"),
        ("block", ["step_requires_gate"], "ask"),
        ("block", ["step_requires_gate", "tool_allowlist"], "deny"),
        ("block", [], "deny"),
    ],
)
def test_decision_table(action, rules, expected, severity):
    runner = Mock()
    runner.is_task_closed.return_value = False
    runner.is_task_open.return_value = True
    decider = KyvvuGuardian(runner, agent_id="test", approver_capable=True)
    result = EvalResult(
        action=Action(action),
        risk_score=0.5,
        policies=[
            PolicyResult(policy_id=i, name=rule, rule_type=rule, severity=severity, violated=True)
            for i, rule in enumerate(rules)
        ],
    )
    runner.evaluate.side_effect = [KyvvuBlockedError(result), result] if action == "block" else [result]
    hook = Hook(
        "steps/toolCallRequest",
        "session",
        "test",
        "request",
        datetime.now(timezone.utc).isoformat(),
        {"tool": {"name": "Bash"}, "arguments": {"command": "echo hi"}},
    )
    decision = decider.decide(hook)
    assert decision.decision == expected
    if action == "warn":
        assert decision.reason_codes == ["kyvvu_warn"]
        assert "tool_allowlist" in decision.reasoning
