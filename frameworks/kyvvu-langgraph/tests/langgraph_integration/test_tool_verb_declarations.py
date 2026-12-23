"""LangGraph tool callbacks honor explicit read and write declarations."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_langgraph import KyvvuLangGraphHandler
from kyvvu_engine.schemas import Action, EvalResult
from kyvvu_templates import BehaviorTemplate


def _handler(**options: object) -> KyvvuLangGraphHandler:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="graph-tools",
        agent_id="agent-tools", **options,  # type: ignore[arg-type]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return KyvvuLangGraphHandler(kv)


def _tool_verb(handler: KyvvuLangGraphHandler, name: str) -> str:
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root)
    tool_run = uuid4()
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    handler.on_tool_start(
        serialized={"name": name}, input_str="input", run_id=tool_run,
        parent_run_id=root, metadata={"langgraph_node": "tools"},
    )
    evaluated = handler.kv.runner.evaluate.call_args.args[0]
    handler.on_tool_end(output="done", run_id=tool_run, parent_run_id=root)
    recorded = [
        call.args[0] for call in handler.kv.runner.record.call_args_list
        if call.args[0].step_name == name
    ]
    assert len(recorded) == 1
    assert evaluated.kind.value == recorded[0].kind.value == "step.resource"
    assert evaluated.step_name == recorded[0].step_name == name
    assert evaluated.verb == recorded[0].verb
    assert recorded[0].properties["langgraph"]["node_name"] == "tools"
    assert recorded[0].verb is not None
    return recorded[0].verb.value


@pytest.mark.parametrize(("name", "verb"), [
    ("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST"),
])
def test_undeclared_graph_tool_records_the_verb_of_its_name(name: str, verb: str) -> None:
    assert _tool_verb(_handler(), name) == verb


def test_read_only_graph_tool_requires_an_exact_name() -> None:
    assert _tool_verb(_handler(read_only_tools=["query_kb"]), "query_kb") == "GET"
    assert _tool_verb(_handler(read_only_tools=["query_kb"]), "query_kb2") == "POST"


def test_declared_write_graph_tool_overrides_read_name_template() -> None:
    assert _tool_verb(_handler(write_tools=["search_kb"]), "search_kb") == "POST"


def test_declared_write_graph_tool_overrides_custom_template_get(tmp_path) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "read_graph.yaml"
    path.write_text("""
name: read-graph
version: "1"
rules:
  - id: start
    match: {event: on_chain_start}
    behavior: {kind: task.start, step_name: graph}
  - id: end
    match: {event: on_chain_end}
    behavior: {kind: task.end, step_name: graph}
  - id: error
    match: {event: on_chain_error}
    behavior: {kind: task.error, step_name: graph}
  - id: tool
    match: {event: on_tool_start}
    behavior: {kind: step.resource, verb: GET, step_name: "{{ name }}"}
""")
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="graph-tools",
        agent_id="agent-tools", write_tools=["search_kb"],  # type: ignore[call-arg]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    handler = KyvvuLangGraphHandler(kv, template=BehaviorTemplate.from_path(path))
    assert _tool_verb(handler, "search_kb") == "POST"


@pytest.mark.parametrize(
    "properties",
    [
        {"data": {"classification": "pii"}},
        {"target": {"trust": "untrusted"}},
    ],
)
def test_graph_tool_with_sensitive_properties_needs_a_verb_declaration(
    properties: dict[str, object],
) -> None:
    handler = _handler()
    root = uuid4()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root)
    with pytest.raises(KyvvuConfigError, match="search_kb"):
        handler.on_tool_start(
            serialized={"name": "search_kb"}, input_str="query", run_id=uuid4(),
            parent_run_id=root,
            metadata={"langgraph_node": "tools", "kyvvu": properties},
        )
