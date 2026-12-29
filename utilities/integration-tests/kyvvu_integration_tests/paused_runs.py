"""A run that pauses with LangGraph's ``interrupt()`` continues in the same task when it resumes."""
# ruff: noqa: S101 - shared real-host test assertions
from __future__ import annotations

import asyncio
import logging
import warnings
from importlib import import_module
from typing import Any, TypedDict

import pytest

MODES = ("invoke", "ainvoke", "stream")
NEW_TASK_WARNING = (
    "This run continues an earlier run in a new task. Policies that look at earlier steps do not "
    "see the steps from before the pause. Use interrupt() or KyvvuMiddleware to keep them."
)
#: An email may not be sent after customer data was read in the same task.
NO_EMAIL_AFTER_CRM = {
    "name": "no email after customer data", "rule_type": "not", "severity": "critical",
    "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "all_of", "params": {"conditions": [
        {"rule_type": "field_in_list", "params": {"field": "step_name", "values": ["send_email"]}},
        {"rule_type": "history_contains", "params": {
            "kind": "step.resource", "verb": "GET", "count_attempts": False,
        }},
    ]}}},
}


class State(TypedDict, total=False):
    value: str


class TaskSink:
    runs_inline = True

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.steps.extend({**step, "task_id": task_id} for step in steps)
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        pass

    @property
    def kinds(self) -> list[str]:
        return [step["kind"] for step in self.steps]

    @property
    def tasks(self) -> list[str]:
        return list(dict.fromkeys(step["task_id"] for step in self.steps))

    def names(self, task_id: str | None = None) -> list[str]:
        return [step["step_name"] for step in self.steps
                if step["kind"].startswith("step.") and task_id in (None, step["task_id"])]


def waiting(state: Any) -> list[Any]:
    """The interrupts that still wait for an answer. Older LangGraph also lists the ones of a finished node."""
    return [item for task in state.tasks if getattr(task, "result", None) is None for item in task.interrupts]


def handler_type(graph: bool) -> Any:
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    return module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler


def client(*policies: dict[str, Any]) -> tuple[Any, TaskSink]:
    kv = import_module("kyvvu").Kyvvu(
        agent_id="paused-runs", api_key="", policies=list(policies), log_location="none",
        read_only_tools=["read_crm"], write_tools=["send_email", "delete_customer"],
    )
    sink = TaskSink()
    kv.runner._exporters.append(sink)
    return kv, sink


class World:
    """One client, one handler and a graph: read the CRM, ask a person, delete, send an email."""

    def __init__(self, graph: bool, *policies: dict[str, Any], ask: str = "approval", **compile_options: Any) -> None:
        tools = import_module("langchain_core.tools")
        api = import_module("langgraph.graph")
        types = import_module("langgraph.types")
        runnables = import_module("langchain_core.runnables")
        self.graph = graph
        self.kv, self.sink = client(*policies)
        self.handler = handler_type(graph)(self.kv)
        self.ran: list[str] = []
        world = self

        def body(name: str) -> Any:
            def run() -> str:
                world.ran.append(name)
                return name
            run.__name__, run.__doc__ = name, f"Run {name}."
            return tools.tool(run)

        read_crm, delete_customer, send_email = (body(n) for n in ("read_crm", "delete_customer", "send_email"))

        def waits_inside() -> str:
            """Ask a person from inside the tool body."""
            return str(types.interrupt("Continue?"))

        inner_tool = tools.tool(waits_inside)

        def read(state: State, config: Any) -> State:
            read_crm.invoke({}, config)
            return {"value": "read"}

        def decide(state: State, config: Any) -> State:
            if ask == "approval":
                if world.handler.approval("Delete the customer?", name="delete_customer"):
                    delete_customer.invoke({}, config)
            elif ask == "tool":
                inner_tool.invoke({}, config)
            elif ask == "interrupt":
                types.interrupt("Continue?")
            return {"value": "decided"}

        def send(state: State, config: Any) -> State:
            send_email.invoke({}, config)
            return {"value": "sent"}

        for node in (read, decide, send):
            node.__annotations__["config"] = runnables.RunnableConfig
        builder = api.StateGraph(State)
        builder.add_node("read", read)
        if ask in ("subgraph", "approval in subgraph"):
            inner = api.StateGraph(State)
            if ask == "subgraph":
                inner.add_node("wait", lambda state: {"value": str(types.interrupt("Continue?"))})
            else:
                def approve(state: State, config: Any) -> State:
                    if world.handler.approval("Delete the customer?", name="delete_customer"):
                        delete_customer.invoke({}, config)
                    return {"value": "decided"}

                approve.__annotations__["config"] = runnables.RunnableConfig
                inner.add_node("wait", approve)
            inner.add_edge(api.START, "wait")
            inner.add_edge("wait", api.END)
            builder.add_node("decide", inner.compile())
        else:
            builder.add_node("decide", decide)
        builder.add_node("send", send)
        builder.add_edge(api.START, "read")
        builder.add_edge("read", "decide")
        builder.add_edge("decide", "send")
        builder.add_edge("send", api.END)
        self.app = builder.compile(
            checkpointer=import_module("langgraph.checkpoint.memory").InMemorySaver(), **compile_options,
        )

    def config(self, thread: str = "thread", handler: Any = None) -> dict[str, Any]:
        return {"configurable": {"thread_id": thread}, "callbacks": [handler or self.handler]}

    def run(self, mode: str, value: Any = None, thread: str = "thread", handler: Any = None, *, first: bool = False,
            ) -> list[Any]:
        """Run once and return the interrupts that the thread now waits for."""
        value = {"value": "go"} if first else value
        config = self.config(thread, handler)
        if mode == "invoke":
            self.app.invoke(value, config)
        elif mode == "ainvoke":
            asyncio.run(self.app.ainvoke(value, config))
        else:
            list(self.app.stream(value, config, stream_mode="values"))
        return waiting(self.app.get_state({"configurable": {"thread_id": thread}}))

    def answer(self, waiting: list[Any], approved: bool = True) -> Any:
        command = import_module("langgraph.types").Command
        value = waiting[0].value
        if isinstance(value, dict) and "kyvvu_approval" in value:
            return command(resume=import_module("kyvvu_langchain").approval_answer(value, approved))
        return command(resume="yes")

    def nothing_is_kept(self) -> None:
        self.kv.runner.flush()
        handler = self.handler
        assert not self.kv.active_task_ids and self.kv._paused_tasks == {}
        assert not any((handler.root_run_ids, handler.runs_by_root, handler._threads, handler._pausing,
                        handler.owned_tasks, handler.pending_steps, handler._chain_depth))

    def stop(self) -> None:
        self.kv.runner.stop()


def check_policy_sees_the_steps_before_the_pause(graph: bool, mode: str, approved: bool) -> None:
    """The email is blocked after the pause, because the CRM was read before it."""
    world = World(graph, NO_EMAIL_AFTER_CRM)
    try:
        waiting = world.run(mode, first=True)
        assert len(waiting) == 1 and world.ran == ["read_crm"]
        assert world.sink.steps == [] and len(world.kv.active_task_ids) == 1
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError, match="no email after customer data"):
            world.run(mode, world.answer(waiting, approved))
        assert "send_email" not in world.ran
        assert ("delete_customer" in world.ran) is approved
        world.kv.runner.flush()
        assert len(world.sink.tasks) == 1
        assert world.sink.kinds.count("task.start") == 1 and world.sink.kinds[-1] == "task.error"
        blocked = [step for step in world.sink.steps if step["step_name"] == "send_email"]
        assert [step["output"]["status"] for step in blocked] == ["blocked"]
        world.nothing_is_kept()
    finally:
        world.stop()


def check_one_task_for_a_paused_run(graph: bool, mode: str, ask: str = "approval", *, fresh_handler: bool = False,
                                    caplog: Any = None) -> None:
    """The trace has one task, with one ``task.start``, one question, one answer and one ``task.end``."""
    world = World(graph, ask=ask)
    try:
        if caplog is not None:
            caplog.set_level(logging.WARNING)
        waiting = world.run(mode, first=True)
        assert len(waiting) == 1 and world.sink.steps == []
        if fresh_handler:
            world.handler = handler_type(graph)(world.kv)
        assert world.run(mode, world.answer(waiting)) == []
        world.kv.runner.flush()
        kinds = world.sink.kinds
        assert len(world.sink.tasks) == 1
        assert (kinds.count("task.start"), kinds.count("task.end"), kinds[-1]) == (1, 1, "task.end")
        names = world.sink.names()
        assert names.count("user_input") == names.count("agent_response") == 1
        assert names.index("read_crm") < names.index("send_email") < names.index("agent_response")
        assert "send_email" in world.ran
        assert caplog is None or NEW_TASK_WARNING not in caplog.text
        world.nothing_is_kept()
    finally:
        world.stop()


def check_resume_without_the_task_is_refused(graph: bool, mode: str, gone: str) -> None:
    """A resume with another client, or after the task expired, raises ``KyvvuConfigError``."""
    world = World(graph)
    other, _ = client()
    try:
        waiting = world.run(mode, first=True)
        handler = None
        if gone == "other client":
            handler = handler_type(graph)(other)
        else:
            [task_id] = world.kv.active_task_ids
            world.kv._forget_task(task_id, ended=False)
        with pytest.raises(import_module("kyvvu").KyvvuConfigError, match="is gone, so the run cannot continue"):
            world.run(mode, world.answer(waiting), handler=handler)
        assert world.ran == ["read_crm"]
    finally:
        other.runner.stop()
        world.stop()


def check_two_paused_threads_keep_their_own_task(graph: bool, mode: str) -> None:
    world = World(graph)
    try:
        first = world.run(mode, thread="a", first=True)
        second = world.run(mode, thread="b", first=True)
        assert len(world.kv.active_task_ids) == 2
        assert world.run(mode, world.answer(second), thread="b") == []
        assert world.run(mode, world.answer(first), thread="a") == []
        world.kv.runner.flush()
        assert len(world.sink.tasks) == 2
        for task_id in world.sink.tasks:
            names = world.sink.names(task_id)
            assert names.count("read_crm") == names.count("send_email") == names.count("user_input") == 1
        assert world.sink.kinds.count("task.end") == 2
        world.nothing_is_kept()
    finally:
        world.stop()


def check_a_new_question_closes_the_paused_task(graph: bool, mode: str) -> None:
    world = World(graph)
    try:
        world.run(mode, first=True)
        waiting = world.run(mode, first=True)
        world.kv.runner.flush()
        [closed] = world.sink.tasks
        assert world.sink.kinds[-1] == "task.end" and "send_email" not in world.sink.names(closed)
        assert world.run(mode, world.answer(waiting)) == []
        world.kv.runner.flush()
        assert len(world.sink.tasks) == 2 and world.sink.kinds.count("task.end") == 2
        world.nothing_is_kept()
    finally:
        world.stop()


def check_none_continues_a_task_paused_by_interrupt(graph: bool, mode: str) -> None:
    """A run with ``None`` as input continues the task that ``interrupt()`` paused, and does not close it."""
    world = World(graph)
    try:
        world.run(mode, first=True)
        [task_id] = world.kv.active_task_ids
        waiting = world.run(mode, None)
        assert world.kv.active_task_ids == {task_id} and world.sink.steps == []
        assert world.run(mode, world.answer(waiting)) == []
        world.kv.runner.flush()
        assert world.sink.tasks == [task_id]
        assert world.sink.kinds.count("task.start") == world.sink.kinds.count("task.end") == 1
        world.nothing_is_kept()
    finally:
        world.stop()


def check_none_without_a_paused_task_warns(graph: bool, mode: str, pause: str, caplog: Any) -> None:
    """After ``interrupt_before``, ``interrupt_after`` or an error, the resumed run is a new task and says so."""
    kyvvu = import_module("kyvvu")
    if pause == "error":
        world = World(graph, NO_EMAIL_AFTER_CRM, ask="none")
    else:
        world = World(graph, ask="none", **{pause: ["send"] if pause == "interrupt_before" else ["read"]})
    try:
        with caplog.at_level(logging.WARNING):
            if pause == "error":
                with pytest.raises(kyvvu.KyvvuBlockedError):
                    world.run(mode, first=True)
            else:
                world.run(mode, first=True)
            assert NEW_TASK_WARNING not in caplog.text
            world.kv.runner.flush()
            assert len(world.sink.tasks) == 1 and not world.kv.active_task_ids
            world.run(mode, None)
        assert caplog.text.count(NEW_TASK_WARNING) == 1
        world.kv.runner.flush()
        first, second = world.sink.tasks
        # The policies of the second task do not see the steps of the first one.
        assert "read_crm" in world.sink.names(first) and "read_crm" not in world.sink.names(second)
        if pause == "error":
            assert world.ran == ["read_crm", "send_email"]
        world.nothing_is_kept()
    finally:
        world.stop()



# -- on_block="ask": the same behavior for the middleware and both callback handlers ---------------

HOW = ("middleware", "langchain handler", "langgraph handler")
NEEDS_APPROVAL = {
    "name": "delete needs approval", "rule_type": "step_requires_gate", "severity": "critical",
    "enforcement_point": "step_execution",
    "params": {"target_kinds": ["step.resource"], "target_verb": "DELETE", "gate_kind": "human", "bind": "action"},
}


class Asking:
    """An agent from ``create_agent`` whose model asks for the given tool calls, one list per turn."""

    def __init__(self, how: str, *turns: list[tuple[str, dict[str, Any]]], policies: Any = (NEEDS_APPROVAL,),
                 checkpointer: bool = True, on_block: str = "ask") -> None:
        fake = import_module("langchain_core.language_models.fake_chat_models")
        messages = import_module("langchain_core.messages")
        tools = import_module("langchain_core.tools")
        self.how = how
        self.kv, self.sink = client(*policies)
        self.ran: list[str] = []
        asking = self

        def body(name: str) -> Any:
            def run(customer: str = "") -> str:
                asking.ran.append(f"{name} {customer}".strip())
                return name
            run.__name__, run.__doc__ = name, f"Run {name}."
            return tools.tool(run)

        Model = type("Model", (fake.GenericFakeChatModel,), {"bind_tools": lambda self, tools, **kwargs: self})
        script = [messages.AIMessage("", tool_calls=[
            {"name": name, "args": args, "id": f"call-{turn}-{index}"} for index, (name, args) in enumerate(calls)
        ]) for turn, calls in enumerate(turns)]
        middleware = []
        self.callbacks: list[Any] = []
        if how == "middleware":
            middleware.append(import_module("kyvvu_langchain.middleware").KyvvuMiddleware(self.kv, on_block=on_block))
        else:
            self.callbacks.append(handler_type(how == "langgraph handler")(self.kv, on_block=on_block))
        saver = import_module("langgraph.checkpoint.memory").InMemorySaver() if checkpointer else None
        model = Model(messages=iter([*script, messages.AIMessage("done")]))
        agent_tools = [body(name) for name in ("read_crm", "delete_customer", "send_email")]
        if how == "middleware":
            self.app = import_module("langchain.agents").create_agent(
                model, agent_tools, middleware=middleware, checkpointer=saver,
            )
        else:
            # LangGraph's own agent, so that the LangGraph tests need no langchain package.
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                self.app = import_module("langgraph.prebuilt").create_react_agent(
                    model, agent_tools, checkpointer=saver,
                )

    def run(self, mode: str, value: Any = None, *, first: bool = False) -> list[Any]:
        """Run once and return the interrupts that the thread now waits for."""
        value = {"messages": [("user", "go")]} if first else value
        config = {"configurable": {"thread_id": "thread"}, "callbacks": self.callbacks}
        if mode == "invoke":
            self.app.invoke(value, config)
        elif mode == "ainvoke":
            asyncio.run(self.app.ainvoke(value, config))
        else:
            list(self.app.stream(value, config, stream_mode="values"))
        return waiting(self.app.get_state(config))

    def answers(self, waiting: list[Any], approve: Any) -> Any:
        """Answer every waiting question; *approve* says for a question whether its call is approved."""
        answer = import_module("kyvvu_langchain").approval_answer
        return import_module("langgraph.types").Command(
            resume={item.id: answer(item.value, bool(approve(item.value["question"]))) for item in waiting},
        )

    def gates(self) -> list[tuple[Any, str]]:
        self.kv.runner.flush()
        return [(step["properties"].get("approves"), step["output"].get("decision") or step["output"]["status"])
                for step in self.sink.steps if step["kind"] == "step.gate" and step["step_name"] != "interrupt"]

    def stop(self) -> None:
        self.kv.runner.stop()


def check_ask_approved_call_runs_once(how: str, mode: str) -> None:
    asking = Asking(how, [("delete_customer", {"customer": "a"})])
    try:
        [waiting] = asking.run(mode, first=True)
        assert asking.ran == [] and asking.sink.steps == []
        assert waiting.value["name"] == "delete_customer" and "'customer': 'a'" in waiting.value["question"]
        assert asking.run(mode, asking.answers([waiting], lambda question: True)) == []
        assert asking.ran == ["delete_customer a"]
        assert asking.gates() == [("call-0-0", "pass")]
        assert len(asking.sink.tasks) == 1 and asking.sink.kinds[-1] == "task.end"
        deleted = [step for step in asking.sink.steps if step["step_name"] == "delete_customer"]
        assert [(s["kind"], s["output"].get("status")) for s in deleted] == [
            ("step.gate", None), ("step.resource", "success"),
        ]
    finally:
        asking.stop()


def check_ask_rejected_call_does_not_run(how: str, mode: str) -> None:
    """The model reads the rejection with the middleware; a callback handler raises the block."""
    asking = Asking(how, [("delete_customer", {"customer": "a"})])
    try:
        waiting = asking.run(mode, first=True)
        rejected = asking.answers(waiting, lambda question: False)
        if how == "middleware":
            assert asking.run(mode, rejected) == []
        else:
            with pytest.raises(import_module("kyvvu").KyvvuBlockedError, match="delete needs approval"):
                asking.run(mode, rejected)
        assert asking.ran == []
        assert asking.gates() == [("call-0-0", "deny")]
        blocked = [s for s in asking.sink.steps if s["kind"] == "step.resource"]
        assert [(s["step_name"], s["output"]["status"]) for s in blocked] == [("delete_customer", "blocked")]
        assert len(asking.sink.tasks) == 1
        assert asking.sink.kinds[-1] == ("task.end" if how == "middleware" else "task.error")
    finally:
        asking.stop()


def check_ask_two_calls_get_their_own_answer(how: str, mode: str, approved: str) -> None:
    """Two deletes in one turn: only an approved call runs."""
    asking = Asking(how, [("delete_customer", {"customer": "a"}), ("delete_customer", {"customer": "b"})])
    try:
        waiting = asking.run(mode, first=True)
        assert len(waiting) == 2 and asking.ran == []
        answers = asking.answers(waiting, lambda question: f"'customer': '{approved}'" in question)
        if how == "middleware":
            asking.run(mode, answers)
        else:
            with pytest.raises(import_module("kyvvu").KyvvuBlockedError):
                asking.run(mode, answers)
        only = [f"delete_customer {approved}"] if approved in "ab" else []
        # A callback handler ends the run at the first rejection, so it may not reach the approved call.
        assert asking.ran == only if how == "middleware" else asking.ran in (only, [])
        if how == "middleware":
            decisions = {"call-0-0": "pass" if approved == "a" else "deny",
                         "call-0-1": "pass" if approved == "b" else "deny"}
            assert dict(asking.gates()) == decisions and len(asking.gates()) == 2
        assert all(decision in ("pass", "deny", "abandoned") for _, decision in asking.gates())
        assert len(asking.sink.tasks) == 1
    finally:
        asking.stop()


def check_ask_without_a_checkpointer(how: str, mode: str) -> None:
    asking = Asking(how, [("delete_customer", {"customer": "a"})], checkpointer=False)
    try:
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError, match="needs a checkpointer"):
            _run_without_thread(asking, mode)
        assert asking.ran == []
    finally:
        asking.stop()


def _run_without_thread(asking: Asking, mode: str) -> None:
    value, config = {"messages": [("user", "go")]}, {"callbacks": asking.callbacks}
    if mode == "invoke":
        asking.app.invoke(value, config)
    elif mode == "ainvoke":
        asyncio.run(asking.app.ainvoke(value, config))
    else:
        list(asking.app.stream(value, config, stream_mode="values"))


def check_ask_keeps_the_steps_before_the_pause(how: str, mode: str, approved: bool) -> None:
    """Read the CRM, ask for the delete, then send an email: the email is blocked after the pause."""
    asking = Asking(
        how, [("read_crm", {})], [("delete_customer", {"customer": "a"})], [("send_email", {})],
        policies=(NEEDS_APPROVAL, NO_EMAIL_AFTER_CRM),
    )
    kyvvu = import_module("kyvvu")
    try:
        waiting = asking.run(mode, first=True)
        assert asking.ran == ["read_crm"] and len(waiting) == 1
        expected = "no email after customer data" if approved or how == "middleware" else "delete needs approval"
        with pytest.raises(kyvvu.KyvvuBlockedError, match=expected):
            asking.run(mode, asking.answers(waiting, lambda question: approved))
        assert asking.ran == (["read_crm", "delete_customer a"] if approved else ["read_crm"])
        asking.kv.runner.flush()
        assert len(asking.sink.tasks) == 1
        assert asking.sink.kinds.count("task.start") == 1 and asking.sink.kinds[-1] == "task.error"
        assert not asking.kv.active_task_ids and asking.kv._paused_tasks == {}
    finally:
        asking.stop()


def check_ask_one_of_two_answers(how: str, mode: str) -> None:
    """Only one of two waiting calls is answered: the other is asked again, with one gate per call."""
    asking = Asking(how, [("delete_customer", {"customer": "a"}), ("delete_customer", {"customer": "b"})])
    try:
        waiting = asking.run(mode, first=True)
        assert len(waiting) == 2
        first = next(item for item in waiting if "'customer': 'a'" in item.value["question"])
        [again] = asking.run(mode, asking.answers([first], lambda question: True))
        assert asking.ran == ["delete_customer a"] and "'customer': 'b'" in again.value["question"]
        assert asking.run(mode, asking.answers([again], lambda question: True)) == []
        assert asking.ran == ["delete_customer a", "delete_customer b"]
        assert sorted(asking.gates()) == [("call-0-0", "pass"), ("call-0-1", "pass")]
        assert len(asking.sink.tasks) == 1 and asking.sink.kinds[-1] == "task.end"
    finally:
        asking.stop()


# -- Second review: a pause that does not pause the task, and what a handler keeps ----------------

NO_ANSWER = {
    "name": "no final answer", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.message", "verb": "POST"}}},
}
NO_INPUT = {
    "name": "no input", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.message", "verb": "GET"}}},
}


def _drive(app: Any, mode: str, value: Any, config: Any) -> Any:
    if mode == "ainvoke":
        return asyncio.run(app.ainvoke(value, config))
    return app.invoke(value, config)


def _pausing_graph() -> Any:
    """A graph with its own checkpointer that pauses in its only node."""
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    builder = api.StateGraph(State)
    builder.add_node("wait", lambda state: {"value": str(types.interrupt("Continue?"))})
    builder.add_edge(api.START, "wait")
    builder.add_edge("wait", api.END)
    return builder.compile(checkpointer=import_module("langgraph.checkpoint.memory").InMemorySaver())


def check_inner_pause_does_not_pause_the_task(graph: bool, mode: str, outer: str) -> None:
    """An inner graph pauses and returns, and the outer run finishes: its answer is still checked."""
    api = import_module("langgraph.graph")
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kyvvu = import_module("kyvvu")
    kv, sink = client(NO_ANSWER)
    handler = handler_type(graph)(kv)
    inner = _pausing_graph()
    paused: list[bool] = []

    def start_inner(config: Any) -> str:
        result = inner.invoke({"value": "go"}, {"configurable": {"thread_id": "inner"},
                                                "callbacks": config.get("callbacks")})
        paused.append("__interrupt__" in result)
        return "started"

    if outer == "agent":
        def start_review() -> str:
            """Start a review that waits for a person."""
            return start_inner(import_module("langgraph.config").get_config())

        review = tools.tool(start_review)

        def work(state: State, config: Any) -> State:
            review.invoke({}, config)
            return {"value": "review started"}

        work.__annotations__["config"] = runnables.RunnableConfig
        builder = api.StateGraph(State)
        builder.add_node("work", work)
        builder.add_edge(api.START, "work")
        builder.add_edge("work", api.END)
        app = builder.compile(checkpointer=import_module("langgraph.checkpoint.memory").InMemorySaver())
        config = {"configurable": {"thread_id": "outer"}, "callbacks": [handler]}
    else:
        def wrapper(value: Any, config: Any) -> str:
            return start_inner(config)

        wrapper.__annotations__["config"] = runnables.RunnableConfig
        app = runnables.RunnableLambda(wrapper)
        config = {"callbacks": [handler]}
    try:
        with pytest.raises(kyvvu.KyvvuBlockedError, match="no final answer"):
            _drive(app, mode, {"value": "go"}, config)
        assert paused == [True]
        kv.runner.flush()
        assert not kv.active_task_ids and kv._paused_tasks == {}
        assert sink.kinds[-1] == "task.error"
        assert [step["output"]["status"] for step in sink.steps if step["step_name"] == "agent_response"] == ["blocked"]
        assert not any((handler._threads, handler._pausing, handler.root_run_ids, handler._chain_depth))
    finally:
        kv.runner.stop()


def check_new_handler_for_each_call_keeps_one_gate(graph: bool, mode: str, approved: bool, ask: str) -> None:
    """A pause and a resume with a new handler for each call: the trace has one gate for the call."""
    kyvvu = import_module("kyvvu")
    if ask == "on_block":
        asking = Asking("langgraph handler" if graph else "langchain handler", [("delete_customer", {"customer": "a"})])
        try:
            waiting_for = asking.run(mode, first=True)
            asking.callbacks[:] = [handler_type(graph)(asking.kv, on_block="ask")]
            answers = asking.answers(waiting_for, lambda question: approved)
            if approved:
                asking.run(mode, answers)
            else:
                with pytest.raises(kyvvu.KyvvuBlockedError):
                    asking.run(mode, answers)
            assert asking.gates() == [("call-0-0", "pass" if approved else "deny")]
        finally:
            asking.stop()
        return
    world = World(graph, NEEDS_APPROVAL)
    try:
        waiting_for = world.run(mode, first=True)
        world.handler = handler_type(graph)(world.kv)
        world.run(mode, world.answer(waiting_for, approved))
        world.kv.runner.flush()
        gates = [step["output"].get("decision") or step["output"]["status"] for step in world.sink.steps
                 if step["kind"] == "step.gate" and step["step_name"] == "delete_customer"]
        # A rejection in the node is followed by no call, so that answer stands before no call
        # and is not recorded as a decision. That is the same with one handler for both runs.
        assert gates == (["pass"] if approved else ["abandoned"])
    finally:
        world.stop()


def check_nested_resume_warns(graph: bool, mode: str, caplog: Any) -> None:
    """A graph inside another runnable, where only the inner call has the thread: the resume is a new task."""
    runnables = import_module("langchain_core.runnables")
    command = import_module("langgraph.types").Command
    kv, sink = client()
    inner = _pausing_graph()

    def wrapper(value: Any, config: Any) -> str:
        inner.invoke(value, {"configurable": {"thread_id": "inner"}, "callbacks": config.get("callbacks")})
        return "done"

    wrapper.__annotations__["config"] = runnables.RunnableConfig
    app = runnables.RunnableLambda(wrapper)
    try:
        with caplog.at_level(logging.WARNING):
            _drive(app, mode, {"value": "go"}, {"callbacks": [handler_type(graph)(kv)]})
            assert NEW_TASK_WARNING not in caplog.text
            _drive(app, mode, command(resume="yes"), {"callbacks": [handler_type(graph)(kv)]})
        assert caplog.text.count(NEW_TASK_WARNING) == 1
        kv.runner.flush()
        assert len(sink.tasks) == 2 and not kv.active_task_ids
    finally:
        kv.runner.stop()


def check_blocked_start_leaves_nothing(graph: bool, mode: str) -> None:
    world = World(graph, NO_INPUT)
    try:
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError, match="no input"):
            world.run(mode, first=True)
        assert world.ran == []
        world.nothing_is_kept()
    finally:
        world.stop()


def check_subclass_of_the_interrupt_pauses(graph: bool, mode: str) -> None:
    """An interrupt that subclasses ``GraphInterrupt``, such as ``NodeInterrupt``, pauses the task too."""
    api = import_module("langgraph.graph")
    errors = import_module("langgraph.errors")
    kv, sink = client()
    handler = handler_type(graph)(kv)

    class ReviewNeeded(errors.GraphInterrupt):  # type: ignore[misc, name-defined]
        pass

    def wait(state: State) -> State:
        raise ReviewNeeded((import_module("langgraph.types").Interrupt(value="Continue?"),))

    builder = api.StateGraph(State)
    builder.add_node("wait", wait)
    builder.add_edge(api.START, "wait")
    builder.add_edge("wait", api.END)
    app = builder.compile(checkpointer=import_module("langgraph.checkpoint.memory").InMemorySaver())
    try:
        _drive(app, mode, {"value": "go"}, {"configurable": {"thread_id": "thread"}, "callbacks": [handler]})
        [task_id] = kv.active_task_ids
        assert kv._paused_tasks == {"thread": task_id} and sink.steps == []
        kv.end_task(task_id=task_id)
    finally:
        kv.runner.stop()


def check_own_question_records_no_interrupt_gate(how: str, mode: str) -> None:
    """After an approval the trace has exactly one gate for the call: Kyvvu's own question is not a second one."""
    if how == "on_block":
        asking = Asking("langgraph handler", [("delete_customer", {"customer": "a"})])
        try:
            waiting_for = asking.run(mode, first=True)
            asking.run(mode, asking.answers(waiting_for, lambda question: True))
            asking.kv.runner.flush()
            gates = [(step["step_name"], step["output"].get("decision") or step["output"]["status"])
                     for step in asking.sink.steps if step["kind"] == "step.gate"]
            assert gates == [("delete_customer", "pass")] and asking.ran == ["delete_customer a"]
        finally:
            asking.stop()
        return
    world = World(True, NEEDS_APPROVAL, ask=how)
    try:
        waiting_for = world.run(mode, first=True)
        world.run(mode, world.answer(waiting_for, True))
        world.kv.runner.flush()
        gates = [(step["step_name"], step["output"].get("decision") or step["output"]["status"])
                 for step in world.sink.steps if step["kind"] == "step.gate"]
        assert gates == [("delete_customer", "pass")] and "delete_customer" in world.ran
    finally:
        world.stop()


def check_other_interrupt_keeps_its_gate(mode: str) -> None:
    """An interrupt that is not Kyvvu's question is still recorded as a gate by ``KyvvuLangGraphHandler``."""
    world = World(True, ask="interrupt")
    try:
        waiting_for = world.run(mode, first=True)
        world.run(mode, world.answer(waiting_for))
        world.kv.runner.flush()
        assert [step["step_name"] for step in world.sink.steps if step["kind"] == "step.gate"] == ["interrupt"]
    finally:
        world.stop()
