"""One template governs a handler's steps AND its task boundaries, and a
template that cannot do its job fails at construction, never mid-run.
"""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu, default_template
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate

_ONE_RULE = BehaviorTemplate(
    {
        "name": "one-rule",
        "version": "1.0",
        "rules": [
            {
                "id": "t",
                "match": {"event": "on_tool_start"},
                "behavior": {"kind": "step.resource", "verb": "GET"},
            }
        ],
    }
)


def _kv() -> Kyvvu:
    kv = Kyvvu(api_key="k", agent_id="ag-1")
    kv._runner = MagicMock()
    return kv


def _recorded(kv: Kyvvu) -> list[tuple[str, str]]:
    return [
        (c.args[0].kind.value, c.args[0].step_name)
        for c in kv._runner.record.call_args_list
    ]


def _builtin_with_chain_start(step_name: str) -> BehaviorTemplate:
    data = dict(load("langchain")._data)
    rules = [dict(r) for r in data["rules"]]
    for rule in rules:
        if rule["id"] == "chain_start":
            rule["behavior"] = {"kind": "task.start", "step_name": step_name}
    return BehaviorTemplate({**data, "name": "edited", "rules": rules})


def test_builtin_chain_start_rule_is_live() -> None:
    """The shipped rule names the task after the chain, not 'task.start'."""
    kv = _kv()
    KyvvuLangChainHandler(kv).on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    assert ("task.start", "Agent") in _recorded(kv)


def test_editing_chain_start_changes_the_recorded_boundary() -> None:
    kv = _kv()
    handler = KyvvuLangChainHandler(kv, template=_builtin_with_chain_start("edited-start"))
    handler.on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    assert ("task.start", "edited-start") in _recorded(kv)


def test_template_on_kyvvu_does_not_govern_the_handlers_boundaries() -> None:
    """The handler's template is the only one consulted for its boundaries."""
    kv = Kyvvu(api_key="k", agent_id="ag-1", template=load("decorator"))
    kv._runner = MagicMock()
    handler = KyvvuLangChainHandler(kv, template=_builtin_with_chain_start("from-handler"))
    handler.on_chain_start({"name": "Agent"}, {}, run_id=uuid4())
    assert ("task.start", "from-handler") in _recorded(kv)


def test_missing_boundaries_fail_at_construction() -> None:
    with pytest.raises(KyvvuConfigError) as exc:
        KyvvuLangChainHandler(_kv(), template=_ONE_RULE)
    message = str(exc.value)
    for missing in ("task.start", "task.end", "task.error"):
        assert missing in message
    assert "task.idle" not in message  # the handler never opens one


def test_none_is_refused() -> None:
    with pytest.raises(KyvvuConfigError, match="template=None"):
        KyvvuLangChainHandler(_kv(), template=None)


def test_default_sentinel_is_the_builtin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
    assert KyvvuLangChainHandler(_kv()).template.name == "langchain"
    assert KyvvuLangChainHandler(_kv(), template=default_template).template.name == "langchain"


def test_config_error_from_task_start_is_not_swallowed() -> None:
    handler = KyvvuLangChainHandler(_kv())

    def boom(*_a: object, **_k: object) -> str:
        raise KyvvuConfigError("no agent_id")

    handler.emit_task_start = boom  # type: ignore[method-assign]
    with pytest.raises(KyvvuConfigError, match="no agent_id"):
        handler.on_chain_start({"name": "Agent"}, {}, run_id=uuid4())


def test_unmatched_tool_event_is_recorded_as_step_unknown() -> None:
    """unknown-step recording: a custom template without a rule for an event records step.unknown."""
    kv = _kv()
    # Complete the boundaries but say nothing about tools.
    data = dict(load("langchain")._data)
    rules = [r for r in data["rules"] if not r["id"].startswith("tool_")]
    handler = KyvvuLangChainHandler(kv, template=BehaviorTemplate({**data, "rules": rules}))
    run = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=run)
    tool_run = uuid4()
    handler.on_tool_start({"name": "mystery"}, "in", run_id=tool_run, parent_run_id=run, name="mystery")
    handler.on_tool_end("out", run_id=tool_run, parent_run_id=run)
    assert ("step.unknown", "mystery") in _recorded(kv)
