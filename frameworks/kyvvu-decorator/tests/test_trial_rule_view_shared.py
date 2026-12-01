"""The trial warning and policy evaluation use the same engine rule view."""

from __future__ import annotations

from datetime import datetime, timezone
from io import StringIO
from typing import Any

import pytest
from kyvvu_engine import PolicyEngine, RuleView
from kyvvu_engine.rules import PolicyRule
from kyvvu_engine.rules._helpers import _resolve_field
from kyvvu_engine.schemas import ActionKind, Behavior, EvalContext
from rich.console import Console

from kyvvu import try_cmd


def test_evaluation_and_trial_warning_share_the_behavior_view(monkeypatch: pytest.MonkeyPatch) -> None:
    behavior = Behavior(
        agent_id="agent-1",
        task_id="task-1",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        kind=ActionKind.step_exec,
        step_name="execute",
    )
    calls: list[Behavior] = []
    rule_data: list[RuleView] = []
    view = RuleView(
        kind="step.exec", verb=None, step_name="execute",
        input={"probe": "from-shared-view"}, properties={},
    )

    def stub_rule_view(step: Behavior) -> RuleView:
        calls.append(step)
        return view

    monkeypatch.setattr(RuleView, "from_behavior", staticmethod(stub_rule_view))
    monkeypatch.setattr(PolicyRule, "_registry", PolicyRule._registry.copy())

    @PolicyRule.register(
        name="_test_shared_rule_view",
        description="Observe the rule view passed to the rule",
        params_schema={"field": {"type": "string", "required": True, "path": "full"}},
        enforcement_points=["step_execution"],
    )
    def observe(data: RuleView, params: dict[str, Any], context: Any) -> bool:
        rule_data.append(data)
        return _resolve_field(data, params["field"]) == "from-shared-view"

    policy = {
        "name": "Shared rule view",
        "rule_type": "_test_shared_rule_view",
        "params": {"field": "input.probe"},
        "severity": "critical",
        "enforcement_point": "step_execution",
    }
    engine = PolicyEngine()
    engine.load_policies([policy])
    result = engine.evaluate(
        behavior,
        EvalContext(agent_id="agent-1", task_id="task-1", environment="test"),
    )

    assert result.policies[0].violated is False
    assert rule_data == [view]

    output = StringIO()
    monkeypatch.setattr(try_cmd, "err_console", Console(file=output, width=120))
    try_cmd._warn_unresolved_paths([policy], [behavior])

    assert output.getvalue() == ""
    assert calls == [behavior, behavior]
