"""LangSmith tracing puts its own runs inside a graph node; each call still belongs to the node and its task."""
from __future__ import annotations

from contextvars import Context
from typing import Any, TypedDict
from unittest.mock import MagicMock

import pytest
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_config
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt
from langsmith import Client, run_trees, traceable, tracing_context

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu_integration_tests.recovery import Sink
from kyvvu_langgraph import KyvvuLangGraphHandler

NO_ECHO_IN_PAYMENTS = {
    "name": "no echo in payments", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "all_of", "params": {"conditions": [
        {"rule_type": "field_in_list", "params": {"field": "step_name", "values": ["echo"]}},
        {"rule_type": "field_in_list", "params": {"field": "properties.langgraph.node_name", "values": ["payments"]}},
    ]}}},
}
tracing_on_and_off = pytest.mark.parametrize("run", [False, True], ids=["untraced", "traced"], indirect=True)


class State(TypedDict):
    value: str


@tool
def echo(text: str) -> str:
    """Return the text."""
    return text


@pytest.fixture
def run(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(run_trees, "_CLIENT", Client(api_key="test", session=MagicMock(), auto_batch_tracing=False))
    clients: list[Kyvvu] = []

    def start(work: Any, sink: Sink, *policies: dict[str, Any]) -> None:
        clients.append(Kyvvu(api_key="", agent_id="tracing", log_location="none", policies=list(policies)))
        clients[-1].runner._exporters.append(sink)
        builder = StateGraph(State)
        builder.add_node("payments", lambda state: {"value": str(work())})
        builder.add_edge(START, "payments")
        builder.add_edge("payments", END)
        config = {"callbacks": [KyvvuLangGraphHandler(clients[-1])], "configurable": {"thread_id": "one"}}
        builder.compile(checkpointer=InMemorySaver()).invoke({"value": ""}, config)

    with tracing_context(enabled=getattr(request, "param", True)):
        yield start
    for kv in clients:
        kv.runner.stop()


@tracing_on_and_off
def test_policy_on_the_node_blocks_a_tool_call_in_a_traceable_function(run):
    sink = Sink()
    with pytest.raises(KyvvuBlockedError, match="no echo in payments"):
        run(traceable(lambda: echo.invoke({"text": "x"})), sink, NO_ECHO_IN_PAYMENTS)

    assert [step["kind"] for step in sink.steps] == ["task.start", "step.message", "step.resource", "task.error"]


@tracing_on_and_off
def test_interrupt_in_a_traceable_function_is_a_gate_in_the_task(run):
    sink = Sink()
    run(traceable(lambda: RunnableLambda(lambda _: interrupt("Continue?")).invoke({})), sink)

    assert [step["kind"] for step in sink.steps].count("step.gate") == 2
    assert sink.steps[-1]["kind"] == "task.end"


@tracing_on_and_off
def test_trace_header_naming_an_open_node_is_refused(run):
    def work() -> None:
        node = get_config()["callbacks"]
        request = tracing_context(parent={"langsmith-trace": f"20260101T000000000000Z{node.parent_run_id}"})
        handlers = [handler for handler in node.handlers if isinstance(handler, KyvvuLangGraphHandler)]
        with pytest.raises(KyvvuConfigError, match="Cannot resolve callback run"):
            Context().run(request(echo.invoke), {"text": "x"}, {"callbacks": handlers})

    sink = Sink()
    run(work, sink)

    assert [step["kind"] for step in sink.steps] == ["task.start", "step.message", "step.message", "task.end"]
