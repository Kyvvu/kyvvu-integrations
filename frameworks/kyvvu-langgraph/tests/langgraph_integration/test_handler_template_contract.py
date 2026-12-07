"""LangGraph: the handler's template governs its boundaries and is validated
at construction."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_langgraph import KyvvuLangGraphHandler
from kyvvu.templates import load
from kyvvu_templates import BehaviorTemplate


def _kv() -> Kyvvu:
    kv = Kyvvu(api_key="k", agent_id="ag-1")
    kv._runner = MagicMock()
    return kv


def test_langgraph_template_governs_task_boundary() -> None:
    data = dict(load("langgraph")._data)
    rules = [dict(r) for r in data["rules"]]
    for rule in rules:
        if rule["id"] == "chain_start":
            rule["behavior"] = {"kind": "task.start", "step_name": "graph-start"}
    kv = _kv()
    handler = KyvvuLangGraphHandler(kv, template=BehaviorTemplate({**data, "rules": rules}))
    handler.on_chain_start({"name": "G"}, {}, run_id=uuid4())
    recorded = [(c.args[0].kind.value, c.args[0].step_name) for c in kv._runner.record.call_args_list]
    assert ("task.start", "graph-start") in recorded


def test_langgraph_builtin_boundary_is_named_after_the_chain() -> None:
    kv = _kv()
    KyvvuLangGraphHandler(kv).on_chain_start({"name": "G"}, {}, run_id=uuid4())
    recorded = [(c.args[0].kind.value, c.args[0].step_name) for c in kv._runner.record.call_args_list]
    assert ("task.start", "G") in recorded


def test_langgraph_incomplete_template_fails_at_construction() -> None:
    bare = BehaviorTemplate({"name": "bare", "version": "1.0", "rules": []})
    with pytest.raises(KyvvuConfigError, match="task.start"):
        KyvvuLangGraphHandler(_kv(), template=bare)


def test_langgraph_none_is_refused() -> None:
    with pytest.raises(KyvvuConfigError, match="template=None"):
        KyvvuLangGraphHandler(_kv(), template=None)


def test_langgraph_handler_refuses_an_already_active_task() -> None:
    """task ownership applies to LangGraph through the shared chain callbacks."""
    import pytest

    from kyvvu.exceptions import KyvvuConfigError

    kv = _kv()
    kv.start_task()
    with pytest.raises(KyvvuConfigError, match="manages its own task"):
        KyvvuLangGraphHandler(kv).on_chain_start({"name": "G"}, {}, run_id=uuid4())


def test_langgraph_refuses_a_decorated_tool() -> None:
    """tool-call ownership applies through the shared tool callbacks."""
    import pytest

    from kyvvu._task_context import _active_tools
    from kyvvu.exceptions import KyvvuConfigError

    kv = _kv()
    handler = KyvvuLangGraphHandler(kv)

    @kv.step(kind="step.resource", verb="GET")
    def lookup() -> str:
        return "x"

    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "G"}, {}, run_id=root)
    handler.on_tool_start({"name": "lookup"}, "q", run_id=run, parent_run_id=root, name="lookup")
    with pytest.raises(KyvvuConfigError, match="already running and recording"):
        lookup()
    handler.on_tool_end("x", run_id=run, parent_run_id=root)
    assert _active_tools.get() == ()
