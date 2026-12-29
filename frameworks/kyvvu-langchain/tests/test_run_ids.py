"""LangChain lets a caller choose a run's id. The id never decides the task of a new run."""
from contextvars import Context
from threading import Barrier, BrokenBarrierError, Event, Thread
from uuid import uuid4

import pytest
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import START, StateGraph
from langgraph.types import Command, interrupt

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler

NEEDS_APPROVAL = {
    "name": "approval", "rule_type": "step_requires_gate", "severity": "critical",
    "enforcement_point": "step_execution", "params": {"target_kinds": ["step.resource"], "gate_kind": "human"},
}


class Notes(BaseRetriever):
    def _get_relevant_documents(self, query, *, run_manager):
        return []


@pytest.fixture
def world():
    kv = Kyvvu(api_key="", agent_id="run-ids", log_location="none", policies=[NEEDS_APPROVAL])
    handler = KyvvuLangChainHandler(kv)
    sent = []

    @tool
    def send_email(to: str) -> str:
        """Send an email."""
        sent.append(to)
        return "sent"

    yield kv, handler, send_email, sent
    kv.runner.stop()
    assert not (handler.root_run_ids or handler.runs_by_root or handler.pending_steps or kv.active_task_ids)


def approve(kv):
    kv.add_step("step.gate", "approve", output={"decision": "pass"}, properties={"kind": "human"})


@pytest.mark.parametrize("other", [
    lambda send, config: send.invoke({"to": "other"}, config),
    lambda send, config: FakeListChatModel(responses=["hi"]).invoke("hi", config),
    lambda send, config: Notes().invoke("hi", {"callbacks": config["callbacks"]}, run_id=config["run_id"]),
    lambda send, config: RunnableLambda(lambda _: send.invoke({"to": "other"})).invoke(None, config),
    lambda send, chosen: RunnableLambda(
        lambda _, config: send.invoke({"to": "other"}, {**config, "run_id": chosen["run_id"]}),
    ).invoke(None, {"callbacks": chosen["callbacks"]}),
], ids=["tool", "model", "retriever", "chain", "tool in another task"])
def test_a_run_with_the_id_of_an_open_task_is_refused(world, other):
    kv, handler, send_email, sent = world
    task = uuid4()

    def agent(_, config: RunnableConfig):
        approve(kv)
        with pytest.raises(KyvvuConfigError, match="already belongs"):
            Context().run(other, send_email, {"callbacks": [handler], "run_id": task})
        send_email.invoke({"to": "own"}, config)

    RunnableLambda(agent).invoke(None, {"callbacks": [handler], "run_id": task})
    assert sent == ["own"]


def test_an_id_can_be_used_again_inside_its_task(world):
    kv, handler, send_email, sent = world
    step = uuid4()

    def agent(_, config: RunnableConfig):
        for _ in range(2):
            RunnableLambda(lambda x: x).invoke(None, {**config, "run_id": step})
        approve(kv)
        send_email.invoke({"to": "own"}, config)

    RunnableLambda(agent).invoke(None, {"callbacks": [handler]})
    assert sent == ["own"]


def test_a_resumed_task_keeps_its_id(world):
    kv, handler, send_email, sent = world
    task = uuid4()

    def agent(_, config: RunnableConfig):
        interrupt("Continue?")
        approve(kv)
        with pytest.raises(KyvvuConfigError):
            Context().run(RunnableLambda(lambda x: x).invoke, None, {"callbacks": [handler], "run_id": task})
        send_email.invoke({"to": "own"}, config)
        return {}

    graph = StateGraph(dict).add_node("agent", agent).add_edge(START, "agent").compile(checkpointer=InMemorySaver())
    config = {"callbacks": [handler], "configurable": {"thread_id": "1"}}
    graph.invoke({}, {**config, "run_id": task})
    graph.invoke(Command(resume=True), config)
    assert sent == ["own"]


def test_a_chain_cannot_take_the_id_of_a_run_that_resumes(world, monkeypatch):
    kv, handler, send_email, sent = world
    second, resuming, refused = uuid4(), Event(), []
    forget_root = handler.forget_root

    def agent(_, config: RunnableConfig):
        interrupt("Continue?")
        approve(kv)
        send_email.invoke({"to": "own"}, config)
        return {}

    def other():
        resuming.wait(5)
        try:
            RunnableLambda(lambda _: None).invoke(None, {"callbacks": [handler], "run_id": second})
        except KyvvuConfigError as exc:
            refused.append(str(exc))

    def slow(root):
        forget_root(root)
        if root == str(second):
            resuming.set()
            thread.join(0.2)

    graph = StateGraph(dict).add_node("agent", agent).add_edge(START, "agent").compile(checkpointer=InMemorySaver())
    config = {"callbacks": [handler], "configurable": {"thread_id": "1"}}
    graph.invoke({}, config)
    thread = Thread(target=other)
    thread.start()
    monkeypatch.setattr(handler, "forget_root", slow)
    graph.invoke(Command(resume=True), {**config, "run_id": second})
    thread.join()
    assert sent == ["own"]
    assert len(refused) == 1


def test_only_one_of_two_runs_that_start_together_gets_the_id(world, monkeypatch):
    kv, handler, send_email, sent = world
    task, both, refused = uuid4(), Barrier(2), []
    resolve_root = handler.resolve_root

    def slow(run_id, *args, **kwargs):
        if run_id == str(task):
            try:
                both.wait(0.2)
            except BrokenBarrierError:
                pass
        return resolve_root(run_id, *args, **kwargs)

    def agent(_, config: RunnableConfig):
        approve(kv)
        send_email.invoke({"to": "own"}, config)

    def start():
        try:
            RunnableLambda(agent).invoke(None, {"callbacks": [handler], "run_id": task})
        except KyvvuConfigError as exc:
            refused.append(str(exc))

    monkeypatch.setattr(handler, "resolve_root", slow)
    threads = [Thread(target=start) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sent == ["own"]
    assert len(refused) == 1
