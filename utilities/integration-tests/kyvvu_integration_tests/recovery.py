"""Real host regressions for scoped approvals and recovered hard blocks."""
# ruff: noqa: S101 - shared real-host test assertions
from collections.abc import Callable, Sequence
from contextlib import suppress
from importlib import import_module
from typing import Any, TypedDict
from uuid import uuid4

import pytest
from kyvvu_engine import KyvvuBlockedError, KyvvuRunner


class State(TypedDict):
    value: str


class Sink:
    runs_inline = True

    def __init__(self) -> None:
        self.steps: list[dict[str, Any]] = []

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.steps.extend(steps)
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        pass


def setup(
    graph: bool, approval: bool = False, *, approval_window: int | None = 1,
) -> tuple[Any, Any, Sink]:
    kyvvu = import_module("kyvvu")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    policy: dict[str, Any] = {
        "name": "resource approval" if approval else "no resources",
        "rule_type": "step_requires_gate" if approval else "not",
        "params": {"target_kinds": ["step.resource"], "gate_kind": "human", "bind": "action"}
        if approval else {"condition": {"rule_type": "current_is", "params": {"kind": "step.resource"}}},
        "severity": "critical", "enforcement_point": "step_execution",
    }
    if approval and approval_window is not None:
        policy["params"]["max_steps_since_gate"] = approval_window
    kv = kyvvu.Kyvvu(agent_id="recovery", api_key="", policies=[policy], log_location="none")
    sink = Sink()
    kv.runner._exporters.append(sink)
    return kv, handler_type(kv), sink


def check_scoped_approval(graph: bool, *, replay: bool = False) -> None:
    approval_answer = import_module("kyvvu_langchain").approval_answer
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    checkpoint = import_module("langgraph.checkpoint.memory")
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kv, handler, sink = setup(graph, approval=True)
    bodies = []

    def operation(value: str) -> str:
        """Perform a local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)

    def node(state: State, config: Any) -> State:
        handler.approval("Approve first only?")
        operation_tool.invoke({"value": "first"}, config)
        operation_tool.invoke({"value": "second"}, config)
        return state

    node.__annotations__["config"] = runnables.RunnableConfig
    builder = api.StateGraph(State)
    builder.add_node("operation", node)
    builder.add_edge(api.START, "operation")
    builder.add_edge("operation", api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}, "callbacks": [handler]}
    try:
        paused = application.invoke({"value": "local"}, config)
        assert paused.get("__interrupt__")
        assert bodies == []
        try:
            application.invoke(types.Command(resume=approval_answer(paused["__interrupt__"][0].value, True)), config)
        except import_module("kyvvu").KyvvuBlockedError:
            pass
        assert bodies == ["first"]
        kv.runner.flush()
        gate_index = next(i for i, step in enumerate(sink.steps)
                          if step["kind"] == "step.gate" and step.get("output", {}).get("decision") == "pass")
        gate, action = sink.steps[gate_index:gate_index + 2]
        assert action["kind"] == "step.resource"
        assert gate["properties"]["approved_run_id"] == action["action_id"]
        if replay:
            # Retrying the checkpoint replays the first answer, but it must
            # still authorise only the first call in this execution.
            with pytest.raises(import_module("kyvvu").KyvvuBlockedError):
                application.invoke(None, config)
            assert bodies == ["first", "first"]
    finally:
        kv.runner.stop()


def check_replayed_approval(graph: bool, *, fresh_handler: bool) -> None:
    """Checkpointed answers survive node replay and replacement of the handler."""
    approval_answer = import_module("kyvvu_langchain").approval_answer
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    checkpoint = import_module("langgraph.checkpoint.memory")
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kv, handler, sink = setup(graph, approval=True)
    bodies = []

    def operation(value: str) -> str:
        """Perform a local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)

    def node(state: State, config: Any) -> State:
        requested_call = ({"name": "operation", "args": {"value": "first"}} if not bodies
                          else {"args": {"value": "first"}, "name": "operation"})
        handler.approval("First?", name="first", requested_call=requested_call)
        operation_tool.invoke({"type": "tool_call", "id": "first-call", "name": "operation",
                               "args": {"value": "first"}}, config)
        if not fresh_handler:
            handler.approval("Second?", name="second")
            operation_tool.invoke({"type": "tool_call", "id": "second-call", "name": "operation",
                                   "args": {"value": "second"}}, config)
        return state

    node.__annotations__["config"] = runnables.RunnableConfig
    builder = api.StateGraph(State)
    builder.add_node("operation", node)
    builder.add_edge(api.START, "operation")
    builder.add_edge("operation", api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}, "callbacks": [handler]}
    try:
        paused = application.invoke({"value": "local"}, config)
        assert paused.get("__interrupt__")
        assert bodies == []
        if fresh_handler:
            handler = type(handler)(kv)
            config["callbacks"] = [handler]
        first_answer = approval_answer(paused["__interrupt__"][0].value, True)
        resumed = application.invoke(types.Command(resume=first_answer), config)
        assert bodies == ["first"]
        if fresh_handler:
            assert "__interrupt__" not in resumed
        else:
            assert resumed.get("__interrupt__")
            second_answer = approval_answer(resumed["__interrupt__"][0].value, True)
            assert "__interrupt__" not in application.invoke(types.Command(resume=second_answer), config)
            # LangGraph replays the whole node, including the first tool body.
            assert bodies == ["first", "first", "second"]
        kv.runner.flush()
        actions = [step for step in sink.steps if step["kind"] == "step.resource"]
        gates = [step for step in sink.steps
                 if step["kind"] == "step.gate" and step.get("output", {}).get("decision") == "pass"]
        assert len(actions) == len(gates) == len(bodies)
        assert len({gate["action_id"] for gate in gates}) == len(gates)
        assert len({action["action_id"] for action in actions}) == len(actions)
        for gate, action, body in zip(gates, actions, bodies):
            assert sink.steps[sink.steps.index(action) - 1] == gate
            assert gate["step_name"] == body
            assert gate["properties"]["approved_run_id"] == action["action_id"]
        if not fresh_handler:
            assert actions[0]["properties"]["call_id"] == actions[1]["properties"]["call_id"] == "first-call"
        assert sink.steps[-1]["kind"] == "task.end"
    finally:
        kv.runner.stop()


REPEATED_CALL_IDS = {
    "other arguments": ("gate alice mallory", "alice"),
    "same arguments": ("gate alice alice", "alice alice"),
    "back to the first": ("gate alice mallory alice", "alice alice"),
    "own approval": ("gate alice gate mallory alice", "alice mallory alice"),
    "two approvals for one call": ("gate gate alice mallory", "alice"),
    "approval after the block": ("gate alice mallory gate mallory", "alice mallory"),
}


def check_repeated_call_id(graph: bool, plan: str, *, tool_name: str = "pay") -> tuple[list[str], list[dict[str, Any]]]:
    """Run a plan of approvals and payments that all name ``call-1``; return the paid names and the steps."""
    runnables = import_module("langchain_core.runnables")
    kv, handler, sink = setup(graph, approval=True, approval_window=None)
    paid = []

    def pay(to: str) -> None:
        """Pay someone."""
        paid.append(to)

    pay_tool = import_module("langchain_core.tools").tool(tool_name)(pay)

    def agent(_: None, config: Any) -> None:
        for step in plan.split():
            if step == "gate":
                kv.add_step("step.gate", "gate", output={"decision": "pass"}, properties={
                    "kind": "human", "approves": "call-1",
                })
                continue
            with suppress(KyvvuBlockedError):
                pay_tool.invoke({"type": "tool_call", "id": "call-1", "name": tool_name, "args": {"to": step}}, config)

    agent.__annotations__["config"] = runnables.RunnableConfig
    try:
        with suppress(KyvvuBlockedError):
            runnables.RunnableLambda(agent).invoke(None, {"callbacks": [handler]})
        kv.runner.flush()
        return paid, sink.steps
    finally:
        kv.runner.stop()


def check_fallback_block(graph: bool) -> None:
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kv, handler, sink = setup(graph)
    bodies = []

    def operation(value: str) -> str:
        """Perform a local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)
    recovered = []

    def fallback(value: Any) -> str:
        recovered.append("RECOVERED")
        return "RECOVERED"

    inner = runnables.RunnableLambda(lambda x, config: operation_tool.invoke(x, config=config)).with_fallbacks([
        runnables.RunnableLambda(fallback)])
    outer = runnables.RunnableLambda(lambda x, config: inner.invoke(x, config=config))
    try:
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError) as raised:
            outer.invoke({"value": "blocked"}, config={"callbacks": [handler]})
        assert recovered == ["RECOVERED"]
        assert handler.blocked_exception is raised.value
        kv.runner.flush()
        assert bodies == []
        assert sink.steps[-1]["kind"] == "task.error"
        assert handler.is_blocked
        assert handler.blocked_exception is not None
        # Reusing a handler must not poison an unrelated root task.
        assert runnables.RunnableLambda(lambda _: "OK").invoke({}, config={"callbacks": [handler]}) == "OK"
        assert not handler.is_blocked
    finally:
        kv.runner.stop()


def check_toolnode_block() -> None:
    api = import_module("langgraph.graph")
    prebuilt = import_module("langgraph.prebuilt")
    tools = import_module("langchain_core.tools")
    messages = import_module("langchain_core.messages")
    kv, handler, sink = setup(True)
    bodies = []

    def operation(value: str) -> str:
        """Perform a local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)
    recovered: list[Any] = []
    observer = import_module("langchain_core.callbacks").BaseCallbackHandler()

    def observe(outputs: Any, *, parent_run_id: Any = None, **kwargs: Any) -> None:
        if parent_run_id is None:
            recovered.append(outputs)

    observer.on_chain_end = observe
    builder = api.StateGraph(api.MessagesState)
    builder.add_node("tools", prebuilt.ToolNode([operation_tool], handle_tool_errors=True))
    builder.add_edge(api.START, "tools")
    builder.add_edge("tools", api.END)
    graph = builder.compile()
    try:
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError):
            graph.invoke({"messages": [messages.AIMessage(content="", tool_calls=[{
                "name": "operation", "args": {"value": "blocked"}, "id": "call-one", "type": "tool_call",
            }])]}, config={"callbacks": [observer, handler]})
        kv.runner.flush()
        assert bodies == []
        assert sink.steps[-1]["kind"] == "task.error"
        assert handler.is_blocked
        assert len(recovered) == 1
        [message] = [message for message in recovered[0]["messages"] if isinstance(message, messages.ToolMessage)]
        assert message.status == "error"
        assert "blocked" in message.content
    finally:
        kv.runner.stop()


def check_recovered_gate_block(graph: bool) -> None:
    """A blocked approval request is a hard block even if a runnable recovers it."""
    api = import_module("langgraph.graph")
    checkpoint = import_module("langgraph.checkpoint.memory")
    runnables = import_module("langchain_core.runnables")
    kyvvu = import_module("kyvvu")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    kv = kyvvu.Kyvvu(agent_id="gate-recovery", api_key="", log_location="none", policies=[{
        "name": "no gates", "rule_type": "not", "severity": "critical",
        "enforcement_point": "step_execution", "params": {"condition": {
            "rule_type": "current_is", "params": {"kind": "step.gate"},
        }},
    }])
    handler = handler_type(kv)
    sink = Sink()
    kv.runner._exporters.append(sink)
    recovered = []

    def fallback(value: Any) -> dict[str, str]:
        recovered.append("recovered")
        return {"value": "recovered"}

    node = runnables.RunnableLambda(lambda _: handler.approval("Approve?")).with_fallbacks([
        runnables.RunnableLambda(fallback)])
    builder = api.StateGraph(State)
    builder.add_node("approval", node)
    builder.add_edge(api.START, "approval")
    builder.add_edge("approval", api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    try:
        with pytest.raises(kyvvu.KyvvuBlockedError):
            application.invoke({"value": "local"}, config={
                "callbacks": [handler], "configurable": {"thread_id": str(uuid4())},
            })
        assert recovered == ["recovered"]
        kv.runner.flush()
        assert sink.steps[-1]["kind"] == "task.error"
        assert handler.is_blocked
    finally:
        kv.runner.stop()


def check_sibling_cannot_consume_approval(graph: bool) -> None:
    """An unrelated graph node must not borrow a queued native approval."""
    from threading import Event

    approval_answer = import_module("kyvvu_langchain").approval_answer
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    checkpoint = import_module("langgraph.checkpoint.memory")
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kv, handler, sink = setup(graph, approval=True)
    ready, attempted = Event(), Event()
    bodies = []

    def operation(value: str) -> str:
        """Perform a local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)

    def approved_node(state: State) -> dict[str, str]:
        handler.approval("Approve this node's next action?")
        ready.set()
        assert attempted.wait(timeout=10)
        # No action is taken in this node, so its approval must remain unused.
        return {}

    def unrelated_node(state: State, config: Any) -> dict[str, str]:
        types.interrupt("Continue the unrelated node; this is not tool approval")
        assert ready.wait(timeout=10)
        try:
            operation_tool.invoke({"value": "unapproved sibling"}, config)
        finally:
            attempted.set()
        return {}

    unrelated_node.__annotations__["config"] = runnables.RunnableConfig
    builder = api.StateGraph(State)
    for name, node in (("approved", approved_node), ("unrelated", unrelated_node)):
        builder.add_node(name, node)
        builder.add_edge(api.START, name)
        builder.add_edge(name, api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}, "callbacks": [handler]}
    try:
        paused = application.invoke({"value": "local"}, config)
        interrupts = paused["__interrupt__"]
        assert len(interrupts) == 2
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError):
            application.invoke(types.Command(resume={item.id: (approval_answer(item.value, True)
                       if isinstance(item.value, dict) else True) for item in interrupts}), config)
        assert bodies == []
        kv.runner.flush()
        assert sink.steps[-1]["kind"] == "task.error"
    finally:
        attempted.set()
        kv.runner.stop()


def check_changed_approval(graph: bool, *, change: str, fresh_handler: bool) -> None:
    """A real checkpoint's answer cannot approve a substituted request."""
    approval_answer = import_module("kyvvu_langchain").approval_answer
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    checkpoint = import_module("langgraph.checkpoint.memory")
    runnables = import_module("langchain_core.runnables")
    tools = import_module("langchain_core.tools")
    kv, handler, sink = setup(graph, approval=True)
    bodies = []
    changed = False

    def operation(value: str) -> str:
        """Perform a protected operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)

    def node(state: State, config: Any) -> State:
        if change == "native" and not changed:
            types.interrupt("An unrelated native question")
        else:
            name = "second" if changed and change in {"name", "both"} else "first"
            question = "Approve second?" if changed and change in {"question", "both"} else "Approve first?"
            if change == "call":
                handler.approval(question, name=name, requested_call={
                    "name": "operation", "args": {"value": "second" if changed else "first"},
                })
            else:
                handler.approval(question, name=name)
        operation_tool.invoke({"value": "second" if changed else "first"}, config)
        return state

    node.__annotations__["config"] = runnables.RunnableConfig
    builder = api.StateGraph(State)
    builder.add_node("operation", node)
    builder.add_edge(api.START, "operation")
    builder.add_edge("operation", api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}, "callbacks": [handler]}
    try:
        paused = application.invoke({"value": "local"}, config)
        assert paused.get("__interrupt__")
        assert bodies == []
        changed = True
        if fresh_handler:
            handler = type(handler)(kv)
            config["callbacks"] = [handler]
        answer = (True if change == "native" else
                  approval_answer(paused["__interrupt__"][0].value, True))
        with pytest.raises(ValueError, match="approval answer.*token"):
            application.invoke(types.Command(resume=answer), config)
        assert bodies == []
        kv.runner.flush()
        assert not any(step["kind"] == "step.gate" and step.get("output", {}).get("decision") == "pass"
                       for step in sink.steps)
        assert sink.steps[-1]["kind"] == "task.error"
    finally:
        kv.runner.stop()


Row = tuple[str, str | None, str, str, dict[str, str]]

USER_INPUT: Row = ("step.message", "GET", "user_input", "allow", {"status": "success"})
READ: Row = ("step.resource", "GET", "read_crm", "allow", {"status": "success"})
BLOCKED: Row = ("step.resource", "POST", "send_email", "block", {"status": "blocked"})
XYZ_GATE: Row = ("step.gate", None, "xyz_gate", "allow", {"status": "success", "decision": "pass"})
PASS_GATE: Row = ("step.resource", "GET", "pass_gate", "allow", {"status": "success"})
SENT: Row = ("step.resource", "POST", "send_email", "allow", {"status": "success"})
ANSWER: Row = ("step.message", "POST", "agent_response", "allow", {"status": "success"})

GATE_SITUATIONS = ("gate passed", "no gate", "no new call", "other policy")


def check_gate_example(
    run: Callable[[Any, list[Callable[[], str]]], object], situation: str, *,
    before: Sequence[Row] = (), gate: Sequence[Row] = (XYZ_GATE,), after: Sequence[Row] = (),
    runner_only: bool = False,
) -> list[dict[str, Any]]:
    """Compare the trace of an agent that is blocked until it passes a gate, and return its steps.

    ``run(client, plan)`` starts an agent that calls the functions in ``plan`` in order and
    carries on after a block. ``before``, ``gate`` and ``after`` are the rows the framework
    adds; model calls are not compared. With ``runner_only`` the client is an engine runner,
    for a package without ``kyvvu``.
    """
    ran = []

    def read_crm() -> str:
        """Read a customer record."""
        ran.append("read_crm")
        return "customer"

    def send_email() -> str:
        """Send an email."""
        ran.append("send_email")
        return "sent"

    def xyz_gate() -> bool:
        return True

    def pass_gate() -> str:
        """Ask for approval to send an email."""
        client.step("step.gate")(xyz_gate)()
        return "approved"

    hard = situation == "other policy"
    write = {"kind": "step.resource", "verb": "POST"}
    policy = {
        "name": "Sending is restricted", "severity": "critical", "enforcement_point": "step_execution",
        "rule_type": "not" if hard else "step_requires_gate",
        "params": {"condition": {"rule_type": "current_is", "params": write}} if hard
        else {"target_kinds": [write["kind"]], "target_verb": write["verb"]},
    }
    plan, rows = {
        "gate passed": ([read_crm, send_email, pass_gate, send_email], [READ, BLOCKED, *gate, SENT]),
        "no gate": ([read_crm, send_email, send_email], [READ, BLOCKED, BLOCKED]),
        "no new call": ([read_crm, send_email], [READ, BLOCKED]),
        "other policy": ([read_crm, send_email], [READ, BLOCKED]),
    }[situation]
    client: Any = KyvvuRunner(api_key="", policies=[policy], log_location="none") if runner_only else (
        import_module("kyvvu").Kyvvu(
            api_key="", agent_id="gate-example", log_location="none", policies=[policy],
            read_only_tools=["read_crm", "pass_gate"], write_tools=["send_email"],
        ))
    runner = client if runner_only else client.runner
    sink = Sink()
    runner._exporters.append(sink)
    try:
        if hard:
            with pytest.raises(KyvvuBlockedError):
                run(client, plan)
        else:
            run(client, plan)
        runner.flush()
        first, *actions, last = sink.steps
        assert (first["kind"], last["kind"]) == ("task.start", "task.error" if hard else "task.end")
        assert [
            (step["kind"], step.get("verb"), step["step_name"], step["meta"]["kyvvu.eval"]["action"],
             {key: value for key, value in step["output"].items() if key in ("status", "decision")})
            for step in actions if step["kind"] != "step.model"
        ] == [*before, *rows, *(() if hard else after)]
        assert len({step["action_id"] for step in actions}) == len(actions)
        assert ran == ["read_crm", "send_email"][:rows.count(SENT) + 1]
        return sink.steps
    finally:
        runner.stop()
