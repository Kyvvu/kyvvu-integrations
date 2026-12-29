"""LangSmith tracing puts its own runs between an agent and its calls; each call still belongs to one task."""
from __future__ import annotations

import asyncio
import gc
import weakref
from contextvars import Context, copy_context
from threading import Barrier, Event, Thread
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ToolRetryMiddleware
from langchain_core.callbacks import BaseCallbackHandler, dispatch_custom_event
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool
from langsmith import Client, get_current_run_tree, run_trees, traceable, tracing_context

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu_integration_tests.recovery import Sink
from kyvvu_langchain import KyvvuLangChainHandler

START, END = ["task.start", "step.message", "step.model"], ["step.model", "step.message", "task.end"]
TOOL, NESTED_AGENT = ["step.resource"], ["step.model", "step.resource", "step.model"]

both_modes = pytest.mark.parametrize("async_call", [False, True], ids=["invoke", "ainvoke"])
tracing_on_and_off = pytest.mark.parametrize("traced", [False, True], ids=["untraced", "traced"], indirect=True)


class TaskSink(Sink):
    def __init__(self) -> None:
        self.tasks: dict[str, list[dict[str, Any]]] = {}

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.tasks[task_id] = steps
        return True

    @property
    def kinds(self) -> dict[str, list[str]]:
        return {task_id: [step["kind"] for step in steps] for task_id, steps in self.tasks.items()}


class EchoModel(FakeMessagesListChatModel):
    """Call ``echo`` once for each word of the request, then finish."""

    responses: list[Any] = []

    def bind_tools(self, *args: Any, **kwargs: Any) -> EchoModel:
        return self

    def _generate(self, messages: Any, *args: Any, **kwargs: Any) -> ChatResult:
        words = [] if isinstance(messages[-1], ToolMessage) else messages[-1].content.split()
        calls = [{"name": "echo", "args": {"text": word}, "id": word} for word in words]
        return ChatResult(generations=[ChatGeneration(message=AIMessage("", tool_calls=calls))])


class Outer(AgentMiddleware):
    """Run ``before()`` in front of each tool call, and pass every call on."""

    def __init__(self, before: Any = lambda: None) -> None:
        super().__init__()
        self.before = before

    def wrap_tool_call(self, request: Any, handler: Any) -> Any:
        self.before()
        return handler(request)

    async def awrap_tool_call(self, request: Any, handler: Any) -> Any:
        self.before()
        return await handler(request)

    def wrap_model_call(self, request: Any, handler: Any) -> Any:
        return handler(request)

    async def awrap_model_call(self, request: Any, handler: Any) -> Any:
        return await handler(request)


class Inner(Outer):
    pass


class Notes(BaseRetriever):
    def _get_relevant_documents(self, query: str, *, run_manager: Any) -> list[Any]:
        return []


@tool
def echo(text: str) -> str:
    """Return the text."""
    return text


def agent(*middleware: AgentMiddleware, body: Any = echo) -> Any:
    return create_agent(EchoModel(), [body], middleware=middleware)


def ask(text: str = "a") -> dict[str, Any]:
    return {"messages": [("user", text)]}


def run(target: Any, handler: Any, async_call: bool = False, text: str = "a") -> str:
    config = {"callbacks": [handler], "run_id": uuid4()}
    if async_call:
        asyncio.run(target.ainvoke(ask(text), config))
    else:
        target.invoke(ask(text), config)
    return str(config["run_id"])


def trace_header(*run_ids: str) -> dict[str, str]:
    return {"langsmith-trace": ".".join(f"20260101T000000000000Z{run_id}" for run_id in run_ids)}


def refuse(call: Any, *args: Any, **kwargs: Any) -> None:
    with pytest.raises(KyvvuConfigError, match="Cannot resolve callback run"):
        call(*args, **kwargs)


@pytest.fixture(autouse=True)
def traced(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(run_trees, "_CLIENT", Client(api_key="test", session=MagicMock(), auto_batch_tracing=False))
    with tracing_context(enabled=getattr(request, "param", True)):
        yield


@pytest.fixture
def observe() -> Any:
    clients: list[Kyvvu] = []

    def build() -> tuple[KyvvuLangChainHandler, TaskSink]:
        clients.append(Kyvvu(api_key="", agent_id="tracing", log_location="none", policies=[]))
        sink = TaskSink()
        clients[-1].runner._exporters.append(sink)
        return KyvvuLangChainHandler(clients[-1]), sink

    yield build
    for kv in clients:
        kv.runner.stop()


@both_modes
@tracing_on_and_off
@pytest.mark.parametrize("middleware", [(Outer(), Inner()), (ToolRetryMiddleware(),)], ids=["stacked", "retry"])
def test_parallel_tool_calls_are_in_the_agents_task(observe, traced, async_call, middleware):
    handler, sink = observe()
    task_id = run(agent(*middleware), handler, async_call, "a b c")

    assert sink.kinds == {task_id: START + TOOL * 3 + END}
    assert {(step["properties"]["call_id"], step["output"]["status"]) for step in sink.tasks[task_id][3:6]} == {
        ("a", "success"), ("b", "success"), ("c", "success"),
    }


@pytest.mark.parametrize(("work", "kinds"), [
    (lambda: Notes().invoke("query"), TOOL),
    (lambda: RunnableLambda(lambda _: echo.invoke({"text": "chain"})).invoke({}), TOOL),
    (traceable(lambda: traceable(lambda: echo.invoke({"text": "user"}))()), TOOL),
    (lambda: agent(Inner()).invoke(ask()), NESTED_AGENT),
], ids=["retriever", "sub-chain", "user-traceable", "agent"])
@tracing_on_and_off
def test_work_in_middleware_is_in_the_agents_task(observe, traced, work, kinds):
    handler, sink = observe()
    task_id = run(agent(Outer(work)), handler)

    assert sink.kinds == {task_id: START + kinds + TOOL + END}


@tracing_on_and_off
def test_call_in_a_traceable_tool_is_in_the_agents_task(observe, traced):
    @tool("echo")
    @traceable
    def body(text: str, config: RunnableConfig) -> str:
        """Pass the tool's own config on."""
        return str(echo.invoke({"text": text}, config))

    handler, sink = observe()
    task_id = run(agent(body=body), handler)

    assert sink.kinds == {task_id: START + TOOL * 2 + END}


@tracing_on_and_off
def test_a_run_id_can_be_used_again_in_a_traceable_function(observe, traced):
    run_id = uuid4()
    chain = RunnableLambda(lambda _: echo.invoke({"text": "chain"})).with_config(run_id=run_id)

    handler, sink = observe()
    task_id = run(agent(Outer(traceable(lambda: [chain.invoke({}) for _ in range(2)]))), handler)

    assert sink.kinds == {task_id: START + TOOL * 3 + END}


@pytest.mark.parametrize("traced", [False], indirect=True)
def test_call_is_in_the_agents_task_when_tracing_starts_during_the_run(observe, traced):
    def call() -> None:
        with tracing_context(enabled=True):
            RunnableLambda(lambda _: traceable(lambda: echo.invoke({"text": "late"}))()).invoke({})

    handler, sink = observe()
    task_id = run(agent(Outer(before=call)), handler)

    assert sink.kinds == {task_id: START + TOOL * 2 + END}


def test_event_in_a_traceable_function_is_refused_and_langsmith_runs_stay_unknown(observe):
    handler, sink = observe()

    @traceable
    def work() -> None:
        refuse(dispatch_custom_event, "progress", {})
        echo.invoke({"text": "x"})
        assert str(get_current_run_tree().id) not in handler.root_run_ids

    task_id = run(agent(Outer(work)), handler)

    assert sink.kinds == {task_id: START + TOOL * 2 + END}


@both_modes
def test_agents_running_at_once_keep_their_own_calls(observe, async_call):
    handler, sink = observe()
    meet = Barrier(4)

    @tool("echo")
    def together(text: str) -> None:
        """Wait until every agent is in a tool."""
        meet.wait(10)

    target = agent(Outer(), Inner(), body=together)
    configs = [{"callbacks": [handler], "run_id": uuid4()} for _ in "abcd"]
    requests = [ask(text) for text in "abcd"]
    if async_call:
        asyncio.run(target.abatch(requests, configs))
    else:
        target.batch(requests, configs)

    assert sink.kinds == {str(config["run_id"]): START + TOOL + END for config in configs}
    assert [sink.tasks[str(config["run_id"])][3]["properties"]["call_id"] for config in configs] == list("abcd")


@tracing_on_and_off
def test_call_outside_an_agent_is_refused(observe, traced):
    handler, sink = observe()
    call = traceable(lambda: echo.invoke({"text": "x"}, {"callbacks": [handler]}))
    refuse(call)
    stream = agent(Outer()).stream(ask(), {"callbacks": [handler]})
    next(stream)
    assert handler.kv.active_task_ids
    refuse(call)
    list(stream)

    assert list(sink.kinds.values()) == [START + TOOL + END]


@tracing_on_and_off
def test_call_that_outlives_its_task_is_refused(observe, traced):
    kept: list[Any] = []
    handler, _ = observe()
    run(agent(Outer(lambda: kept.append((copy_context(), get_current_run_tree())))), handler)

    refuse(kept[0][0].run, echo.invoke, {"text": "late"})


@tracing_on_and_off
def test_unknown_handler_or_parent_inside_an_agent_is_refused(observe, traced):
    handler, sink = observe()
    others = KyvvuLangChainHandler(handler.kv), observe()[0]

    def work() -> None:
        for other in others:
            refuse(echo.invoke, {"text": "x"}, {"callbacks": [other]})
        parent = uuid4()
        with pytest.raises(KyvvuConfigError, match=str(parent)):
            handler.on_tool_start({"name": "echo"}, "x", run_id=uuid4(), parent_run_id=parent)

    run(agent(Outer(work)), handler)

    assert list(sink.kinds.values()) == [START + TOOL + END]


def test_call_traced_under_another_agent_is_refused(observe):
    handler, sink = observe()

    def start_second() -> None:
        first = get_current_run_tree()
        call = traceable(lambda: echo.invoke({"text": "x"}, {"callbacks": [handler]}))
        second = agent(Outer(lambda: refuse(call, langsmith_extra={"parent": first})))
        Context().run(tracing_context(enabled=True)(run), second, handler)

    run(agent(Outer(start_second)), handler)

    assert list(sink.kinds.values()) == [START + TOOL + END] * 2


@pytest.mark.parametrize("enabled", [False, True], ids=["untraced", "traced"])
@pytest.mark.parametrize("call", [
    lambda config: echo.invoke({"text": "x"}, config),
    lambda config: asyncio.run(echo.ainvoke({"text": "x"}, config)),
    lambda config: EchoModel().invoke("x", config),
    lambda config: Notes().invoke("x", config),
    lambda config: agent().invoke(ask(), config),
    lambda config: dispatch_custom_event("x", {}, config=config),
], ids=["tool", "async-tool", "model", "retriever", "agent", "event"])
def test_trace_header_naming_an_open_run_is_refused(observe, enabled, call):
    handler, sink = observe()

    def request(run_id: str) -> None:
        with tracing_context(parent=trace_header(run_id), enabled=enabled):
            refuse(call, {"callbacks": [handler]})

    def work() -> None:
        open_runs = list(handler.root_run_ids)
        assert len(open_runs) > 2
        for run_id in open_runs:
            Context().run(request, run_id)

    task_id = run(agent(Outer(work)), handler)

    assert sink.kinds == {task_id: START + TOOL + END}


def test_trace_header_is_refused_after_its_request_ended(observe):
    handler, sink = observe()
    looked_up, ended = Event(), Event()

    class Waiting(BaseCallbackHandler):
        def on_tool_start(self, *args: Any, **kwargs: Any) -> None:
            looked_up.set()
            assert ended.wait(10)

    def background() -> None:
        refuse(echo.invoke, {"text": "x"}, {"callbacks": [Waiting(), handler]})
        refused.append(True)

    def request(run_id: str) -> Thread:
        with tracing_context(parent=trace_header(run_id), enabled=False):
            thread = Thread(target=copy_context().run, args=(background,))
            thread.start()
            assert looked_up.wait(10)
        return thread

    def work() -> None:
        thread = Context().run(request, next(iter(handler.root_run_ids)))
        gc.collect()
        ended.set()
        thread.join(10)

    refused: list[bool] = []
    task_id = run(agent(Outer(work)), handler)

    assert refused == [True]
    assert sink.kinds == {task_id: START + TOOL + END}


def test_trace_header_does_not_move_an_agents_call_to_another_task(observe):
    handler, sink = observe()

    def start_second() -> None:
        first = next(iter(handler.root_run_ids))

        @RunnableLambda
        def call(_: Any) -> None:
            with tracing_context(parent=trace_header(str(get_current_run_tree().id), first)):
                echo.invoke({"text": "x"})
                refuse(dispatch_custom_event, "x", {})

        Context().run(tracing_context(enabled=True)(run), agent(Outer(lambda: call.invoke({}))), handler)

    task_id = run(agent(Outer(start_second)), handler)

    assert sorted(sink.kinds.values(), key=len) == [START + TOOL + END, START + TOOL * 2 + END]
    assert sink.kinds[task_id] == START + TOOL + END


@both_modes
def test_nothing_is_kept_after_a_task(observe, async_call):
    handler, _ = observe()
    trees: list[weakref.ref[Any]] = []

    @tool("echo")
    @traceable
    def body(text: str) -> None:
        """Fail on request."""
        trees.append(weakref.ref(get_current_run_tree()))
        if text == "fail":
            raise ValueError(text)

    target = agent(Outer(), Inner(), body=body)
    for _ in range(3):
        run(target, handler, async_call)
        with pytest.raises(ValueError, match="fail"):
            run(target, handler, async_call, "fail")

    gc.collect()
    assert [tree() for tree in trees] == [None] * 6
    for kept in (handler.root_run_ids, handler.runs_by_root, handler.pending_steps, handler.start_times,
                 handler._chain_depth, handler.owned_tasks, handler.kv.active_task_ids):
        assert not kept


# -- An agent that starts inside a traced function ------------------------------


@both_modes
@tracing_on_and_off
def test_agent_started_in_a_traceable_function_has_its_own_task(observe, traced, async_call):
    handler, sink = observe()
    plain = run(agent(), handler, async_call)
    inside = traceable(run)(agent(), handler, async_call)
    nested = traceable(traceable(run))(agent(), handler, async_call)

    assert sink.kinds == {task_id: START + TOOL + END for task_id in (plain, inside, nested)}
    assert not handler.root_run_ids and not handler.kv.active_task_ids


@tracing_on_and_off
def test_the_script_of_the_issue_finishes_with_the_same_steps(observe, traced):
    from langchain_core.language_models.fake_chat_models import GenericFakeChatModel

    handler, sink = observe()
    target = create_agent(GenericFakeChatModel(messages=iter([AIMessage("done"), AIMessage("done")])), [])

    @traceable
    def answer(question: str) -> str:
        result = target.invoke({"messages": [("user", question)]}, {"callbacks": [handler]})
        return str(result["messages"][-1].content)

    assert answer("hi") == "done"
    with tracing_context(enabled=False):
        target.invoke({"messages": [("user", "hi")]}, {"callbacks": [handler]})

    first, second = sink.kinds.values()
    assert first == second == ["task.start", "step.message", "step.model", "step.message", "task.end"]


@tracing_on_and_off
def test_agent_in_a_tool_of_another_agent_joins_that_agents_task(observe, traced):
    @tool("echo")
    def body(text: str) -> str:
        """Ask another agent, from a traced function."""
        traceable(lambda: agent().invoke(ask()))()
        return text

    handler, sink = observe()
    task_id = run(agent(body=body), handler)

    assert sink.kinds == {task_id: START + NESTED_AGENT + TOOL + END}


@pytest.mark.parametrize("enabled", [False, True], ids=["untraced", "traced"])
@pytest.mark.parametrize("call", [
    lambda config: echo.invoke({"text": "x"}, config),
    lambda config: agent().invoke(ask(), config),
    lambda config: traceable(lambda: echo.invoke({"text": "x"}, config))(),
], ids=["tool", "agent", "tool-in-traceable"])
def test_trace_header_alone_cannot_open_a_task(observe, enabled, call):
    handler, sink = observe()
    with tracing_context(parent=trace_header(str(uuid4())), enabled=enabled):
        refuse(call, {"callbacks": [handler]})

    assert sink.kinds == {} and not handler.kv.active_task_ids and not handler.root_run_ids


def test_agent_in_a_traceable_function_under_a_trace_header_does_not_join_the_named_task(observe):
    handler, sink = observe()

    def request(run_id: str) -> None:
        with tracing_context(parent=trace_header(run_id), enabled=True):
            refuse(traceable(lambda: agent().invoke(ask(), {"callbacks": [handler]})))

    task_id = run(agent(Outer(lambda: Context().run(request, next(iter(handler.root_run_ids))))), handler)

    assert sink.kinds == {task_id: START + TOOL + END}
