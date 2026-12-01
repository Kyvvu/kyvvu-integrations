"""Real graph approval flows independent of checkpoint persistence and node style."""
# ruff: noqa: S101 - shared real-host test assertions
import asyncio
from importlib import import_module
from time import sleep
from typing import Any

import pytest

from .recovery import State, setup


def check_runtime_approval(graph: bool, mode: str) -> None:
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    memory = import_module("langgraph.checkpoint.memory")
    tools = import_module("langchain_core.tools")
    runnables = import_module("langchain_core.runnables")
    kv, handler, sink = setup(graph, approval=True)
    observed: list[str] = []

    def protected(value: str) -> str:
        """Perform the approved local operation."""
        observed.append(value)
        return value

    protected_tool = tools.tool(protected)

    def ask() -> None:
        if mode in {"native-first", "sandwich", "sandwich-fresh"}:
            if mode in {"sandwich", "sandwich-fresh"}:
                assert handler.approval("First?", name="first")
            assert types.interrupt("Collect input") == "collected"
        assert handler.approval("Final?", name="final")

    def operation(state: State, config: Any) -> State:
        ask()
        protected_tool.invoke({"value": "approved"}, config)
        return state

    async def async_operation(state: State, config: Any) -> State:
        await asyncio.sleep(0)
        ask()
        await protected_tool.ainvoke({"value": "approved"}, config)
        return state

    operation.__annotations__["config"] = runnables.RunnableConfig
    async_operation.__annotations__["config"] = runnables.RunnableConfig

    saver = memory.InMemorySaver()
    if mode == "slow":
        put = saver.put

        def delayed_put(*args: Any, **kwargs: Any) -> Any:
            sleep(0.1)
            return put(*args, **kwargs)

        saver.put = delayed_put

    builder = api.StateGraph(State)
    builder.add_node("operation", async_operation if mode in {"ainvoke", "astream"} else operation)
    builder.add_edge(api.START, "operation")
    builder.add_edge("operation", api.END)
    app = builder.compile(checkpointer=saver)
    config = {"configurable": {"thread_id": mode}, "callbacks": [handler]}
    kwargs = {"durability": "exit"} if mode == "exit" else {}

    def answer(value: Any) -> Any:
        if value == "Collect input":
            return "collected"
        helper = import_module("kyvvu_langchain").approval_answer
        result = helper(value, True)
        assert value["kind"] == "kyvvu.approval"
        assert result == {"kyvvu_approval": value["kyvvu_approval"], "approved": True}
        return result

    async def run_async() -> None:
        command: Any = {"value": "local"}
        while True:
            if mode == "astream":
                chunks = [chunk async for chunk in app.astream(command, config)]
                paused: dict[str, Any] = next((chunk for chunk in chunks if "__interrupt__" in chunk), {})
            else:
                paused = await app.ainvoke(command, config)
            if "__interrupt__" not in paused:
                break
            assert not observed
            command = types.Command(resume=answer(paused["__interrupt__"][0].value))

    try:
        if mode in {"ainvoke", "astream", "sync-ainvoke"}:
            asyncio.run(run_async())
        else:
            result = app.invoke({"value": "local"}, config, **kwargs)
            pauses = 0
            while "__interrupt__" in result:
                assert not observed
                pauses += 1
                if mode == "sandwich-fresh":
                    handler = type(handler)(kv)
                    config["callbacks"] = [handler]
                result = app.invoke(types.Command(resume=answer(result["__interrupt__"][0].value)), config, **kwargs)
            assert pauses == {"native-first": 2, "sandwich": 3, "sandwich-fresh": 3}.get(mode, 1)
        assert observed == ["approved"]
        kv.runner.flush()
        assert sink.steps[-1]["kind"] == "task.end"
        completed = [step for step in sink.steps
                     if step["kind"] == "step.gate" and step.get("output", {}).get("decision") == "pass"]
        [gate] = completed
        [action] = [step for step in sink.steps if step["kind"] == "step.resource"]
        assert gate["properties"]["approved_run_id"] == action["action_id"]
    finally:
        kv.runner.stop()


def check_rejected_answer_clears_previous_approval(graph: bool) -> None:
    """Recovering an invalid second answer cannot borrow an unused first answer."""
    api = import_module("langgraph.graph")
    types = import_module("langgraph.types")
    memory = import_module("langgraph.checkpoint.memory")
    tools = import_module("langchain_core.tools")
    runnables = import_module("langchain_core.runnables")
    approval_answer = import_module("kyvvu_langchain").approval_answer
    kv, handler, sink = setup(graph, approval=True)
    bodies: list[str] = []
    refused: list[str] = []

    def protected(value: str) -> str:
        """Perform a protected local operation."""
        bodies.append(value)
        return value

    protected_tool = tools.tool(protected)

    def node(state: State, config: Any) -> State:
        handler.approval("First?", name="first")
        try:
            handler.approval("Second?", name="second")
        except ValueError as exc:
            refused.append(str(exc))
        protected_tool.invoke({"value": "unapproved"}, config)
        return state

    node.__annotations__["config"] = runnables.RunnableConfig
    builder = api.StateGraph(State)
    builder.add_node("operation", node)
    builder.add_edge(api.START, "operation")
    builder.add_edge("operation", api.END)
    app = builder.compile(checkpointer=memory.InMemorySaver())
    config = {"configurable": {"thread_id": "invalid-second"}, "callbacks": [handler]}
    try:
        first = app.invoke({"value": "local"}, config)
        first_answer = approval_answer(first["__interrupt__"][0].value, True)
        second = app.invoke(types.Command(resume=first_answer), config)
        assert second.get("__interrupt__")
        assert not bodies
        with pytest.raises(import_module("kyvvu").KyvvuBlockedError):
            app.invoke(types.Command(resume=first_answer), config)
        assert len(refused) == 1 and "token" in refused[0]
        assert not bodies
        kv.runner.flush()
        assert not any(step["kind"] == "step.gate" and step.get("output", {}).get("decision") == "pass"
                       for step in sink.steps)
        assert sink.steps[-1]["kind"] == "task.error"
    finally:
        kv.runner.stop()
