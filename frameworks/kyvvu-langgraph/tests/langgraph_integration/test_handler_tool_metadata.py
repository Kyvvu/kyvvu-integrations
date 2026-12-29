"""LangGraph tool metadata forwarding + node_name coexistence.

Proves that ``KyvvuLangGraphHandler.build_properties`` composes with the
LangChain base hook via ``super()``: a tool's ``metadata['kyvvu']`` self-
declaration is forwarded (LangChain layer), and the
``langgraph.node_name`` is injected on top (LangGraph layer). Uses the mock-
runner LangGraph ``handler`` fixture; asserts on the Behavior passed to
``runner.evaluate``.
"""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def _reset(handler) -> None:  # type: ignore[no-untyped-def]
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)


def _props(handler):  # type: ignore[no-untyped-def]
    return handler.kv.runner.evaluate.call_args[0][0].properties


def _open_task(handler):  # type: ignore[no-untyped-def]
    root = run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)
    _reset(handler)
    return root


def test_langgraph_inherits_metadata_and_node_coexist(handler) -> None:  # type: ignore[no-untyped-def]
    """Both the forwarded metadata AND the injected node_name are present."""
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        metadata={
            "kyvvu": {"data": {"classification": "financial"}},
            "langgraph_node": "tools",
        },
    )
    props = _props(handler)
    # LangChain base layer forwarded the tool self-declaration ...
    assert props["data"]["classification"] == "financial"
    # ... and the LangGraph layer injected the node name via super() composition.
    assert props["langgraph"]["node_name"] == "tools"


def test_langgraph_template_precedence(tmp_path) -> None:  # type: ignore[no-untyped-def]
    """Through LangGraph, metadata overrides a leaf and adds attributes."""
    from unittest.mock import MagicMock

    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler
    from kyvvu_templates import BehaviorTemplate

    yaml_file = tmp_path / "override_lg.yaml"
    yaml_file.write_text("""
name: override-langgraph
version: "1.0"
rules:
  - id: chain_start
    match:
      event: "on_chain_start"
    behavior:
      kind: "task.start"
      step_name: "{{ name | default('chain') }}"

  - id: chain_end
    match:
      event: "on_chain_end"
    behavior:
      kind: "task.end"

  - id: agent_finish
    match:
      event: "on_agent_finish"
    behavior:
      kind: "task.end"

  - id: chain_error
    match:
      event: "on_chain_error"
    behavior:
      kind: "task.error"

  - id: invoice_tool
    match:
      event: "on_tool_start"
      name: "get_invoice"
    behavior:
      kind: "step.resource"
      verb: "GET"
      step_name: "get_invoice"
      properties:
        data:
          classification: "public"
""")
    custom = BehaviorTemplate.from_path(yaml_file)
    kv = Kyvvu(api_key="KvKey-test", agent_key="bot", agent_id="ag-lg",
               read_only_tools=["get_invoice"])  # type: ignore[call-arg]
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    h = KyvvuLangGraphHandler(kv, template=custom)

    root = run_id()
    h.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    h.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        metadata={
            "kyvvu": {"data": {"classification": "financial", "owner": "finance"}},
            "langgraph_node": "worker",
        },
    )
    props = mock_runner.evaluate.call_args[0][0].properties
    assert props["data"] == {"classification": "financial", "owner": "finance"}
    assert props["langgraph"]["node_name"] == "worker"


def test_langgraph_internal_tags_are_not_recorded(handler) -> None:  # type: ignore[no-untyped-def]
    """LangGraph's own tags are left out, node name still injected."""
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        tags=[
            "seq:step:2", "graph:step:1", "langsmith:hidden", "map:key:a", "condition:1", "branch:default",
            "retry:attempt:2",
        ],
        metadata={"langgraph_node": "tools"},
    )
    props = _props(handler)
    assert "tags" not in props
    assert props["langgraph"]["node_name"] == "tools"


def test_langgraph_node_only_no_stray_props(handler) -> None:  # type: ignore[no-untyped-def]
    """node metadata only → node_name set, no stray data/kyvvu keys leak in."""
    root = _open_task(handler)
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="q",
        run_id=run_id(), parent_run_id=root,
        metadata={"langgraph_node": "tools"},
    )
    props = _props(handler)
    # tool_default baseline + node injection, and nothing else.
    assert props == {
        "target": {"resource_type": "tool"},
        "langgraph": {"node_name": "tools"},
        "call_id": str(handler.kv.runner.evaluate.call_args[0][0].action_id),
    }
