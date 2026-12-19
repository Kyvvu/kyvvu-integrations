"""Claude renders every row of the shared harness decision contract."""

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


@pytest.mark.parametrize(
    ("tool_name", "tool_input"),
    [
        ("Bash", {"command": "curl -H 'Authorization: secret-token' https://example.com"}),
        ("WebFetch", {"url": "https://example.com/?token=secret-token"}),
        ("WebSearch", {"query": "private search secret-token"}),
        ("custom_tool", {"prompt": "private prompt secret-token"}),
    ],
)
def test_denial_log_omits_tool_input_by_default(tool_name, tool_input, tmp_path):
    result = SimpleNamespace(
        action="block",
        risk_score=0.9,
        policies=[PolicyResult(
            policy_id=1, name="Restricted tool", rule_type="tool_allowlist",
            severity="high", violated=True,
        ).model_dump()],
    )

    response = _verdict_response(
        Config(enforce=True, log_full_content=False), result, tmp_path,
        event={"tool_name": tool_name, "tool_input": tool_input},
    )

    assert response["hookSpecificOutput"]["permissionDecision"] == "deny"
    (line,) = (tmp_path / "session.log").read_text().splitlines()
    assert line.split(maxsplit=1)[1] == (
        f"BLOCKED   {tool_name:<12}   [policy: Restricted tool, severity: high]"
    )
