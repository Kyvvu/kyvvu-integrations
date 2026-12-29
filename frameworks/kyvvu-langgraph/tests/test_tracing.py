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

    def start(work: Any, sink: Sink, *policies: dict[str, Any]) -> Kyvvu:
        clients.append(Kyvvu(api_key="", agent_id="tracing", log_location="none", policies=list(policies)))
        clients[-1].runner._exporters.append(sink)
        builder = StateGraph(State)
        builder.add_node("payments", lambda state: {"value": str(work())})
        builder.add_edge(START, "payments")
        builder.add_edge("payments", END)
        config = {"callbacks": [KyvvuLangGraphHandler(clients[-1])], "configurable": {"thread_id": "one"}}
        builder.compile(checkpointer=InMemorySaver()).invoke({"value": ""}, config)
        return clients[-1]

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
    kv = run(traceable(lambda: RunnableLambda(lambda _: interrupt("Continue?")).invoke({})), sink)

    # The run waits for an answer, so its task is still open. Close it to read the trace.
    [task_id] = kv.active_task_ids
    assert sink.steps == []
    kv.end_task(task_id=task_id)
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


# -- A graph that starts inside a traced function -------------------------------


class TaskSink(Sink):
    def __init__(self) -> None:
        super().__init__()
        self.tasks: list[list[dict[str, Any]]] = []

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.tasks.append(steps)
        return True


@tracing_on_and_off
def test_graph_started_in_a_traceable_function_has_its_own_task(run):
    sink = TaskSink()
    run(lambda: echo.invoke({"text": "x"}), sink)
    traceable(run)(lambda: echo.invoke({"text": "x"}), sink)
    traceable(traceable(run))(lambda: echo.invoke({"text": "x"}), sink)

    plain, inside, nested = ([step["kind"] for step in task] for task in sink.tasks)
    assert plain == inside == nested == ["task.start", "step.message", "step.resource", "step.message", "task.end"]
    assert [task[0]["properties"]["langgraph"]["thread_id"] for task in sink.tasks] == ["one"] * 3


@tracing_on_and_off
def test_graph_in_a_tool_of_another_graph_joins_that_graphs_task(run):
    def inner() -> str:
        builder = StateGraph(State)
        builder.add_node("inner", lambda state: {"value": echo.invoke({"text": "inner"})})
        builder.add_edge(START, "inner")
        builder.add_edge("inner", END)
        return str(builder.compile().invoke({"value": ""})["value"])

    @tool
    def ask(text: str) -> str:
        """Ask another graph, from a traced function."""
        return str(traceable(inner)())

    sink = TaskSink()
    run(lambda: ask.invoke({"text": "x"}), sink)

    [task] = sink.tasks
    assert [step["step_name"] for step in task if step["kind"] == "step.resource"] == ["echo", "ask"]


@tracing_on_and_off
def test_tool_call_outside_a_graph_is_refused(run):
    sink = TaskSink()
    kv = Kyvvu(api_key="", agent_id="tracing", log_location="none", policies=[])
    kv.runner._exporters.append(sink)
    try:
        with pytest.raises(KyvvuConfigError, match="Cannot resolve callback run"):
            traceable(lambda: echo.invoke({"text": "x"}, {"callbacks": [KyvvuLangGraphHandler(kv)]}))()
    finally:
        kv.runner.stop()
    assert sink.tasks == [] and not kv.active_task_ids


@tracing_on_and_off
def test_trace_header_alone_cannot_open_a_task(run):
    sink = TaskSink()
    with tracing_context(parent={"langsmith-trace": "20260101T000000000000Z11111111-1111-4111-8111-111111111111"}):
        with pytest.raises(KyvvuConfigError, match="Cannot resolve callback run"):
            run(lambda: echo.invoke({"text": "x"}), sink)

    assert sink.tasks == []
