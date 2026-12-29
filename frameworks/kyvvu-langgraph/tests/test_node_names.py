"""Steps carry the node of their own call, and the handler keeps nothing of it."""
from contextvars import Context
from typing import TypedDict
from uuid import uuid4

import pytest
from kyvvu_integration_tests.recovery import Sink
from langchain_core.callbacks import dispatch_custom_event
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import START, StateGraph

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu_langgraph import KyvvuLangGraphHandler


class State(TypedDict, total=False):
    done: bool


@tool
def lookup(query: str) -> str:
    """Look something up."""
    return query


@pytest.fixture
def world():
    kv, sink = Kyvvu(api_key="", agent_id="nodes", log_location="none", policies=[]), Sink()
    kv.runner._exporters.append(sink)
    yield KyvvuLangGraphHandler(kv), sink
    kv.runner.stop()


def graph(work):
    return StateGraph(State).add_node("work", work).add_edge(START, "work").compile()


def nodes(sink):
    return {step["step_name"]: step["properties"].get("langgraph") for step in sink.steps}


def test_a_refused_call_does_not_name_the_node_of_the_final_answer(world):
    handler, sink = world
    task = uuid4()

    def other():
        config = {"callbacks": [handler], "run_id": task, "metadata": {"langgraph_node": "other"}}
        with pytest.raises(KyvvuConfigError, match="already belongs"):
            lookup.invoke({"query": "x"}, config)

    def work(_, config: RunnableConfig):
        lookup.invoke({"query": "x"}, config)
        Context().run(other)
        return {}

    graph(work).invoke({}, {"callbacks": [handler], "run_id": task})
    assert nodes(sink)["lookup"] == {"node_name": "work"}
    assert nodes(sink)["agent_response"] is None


def test_a_custom_event_has_the_name_of_its_node(world):
    handler, sink = world

    def work(_, config: RunnableConfig):
        dispatch_custom_event("progress", {}, config=config)
        return {}

    graph(work).invoke({}, {"callbacks": [handler]})
    assert nodes(sink)["progress"] == {"node_name": "work"}


def test_a_finished_run_leaves_only_the_id_of_its_task(world):
    handler, _ = world

    def work(_, config: RunnableConfig):
        lookup.invoke({"query": "x"}, config)
        return {}

    graph(work).invoke({}, {"callbacks": [handler]})
    kept = {name for name, value in vars(handler).items() if isinstance(value, (dict, set)) and value}
    assert kept == {"ended_tasks"}
