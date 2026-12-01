"""Drive real LangChain and LangGraph runs sequentially and concurrently."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier, Lock
from typing import Any, TypedDict
from uuid import uuid4


class State(TypedDict):
    value: str


def check_framework_tasks(*, graph: bool) -> None:
    kyvvu = import_module("kyvvu")
    tools = import_module("langchain_core.tools")
    runnables = import_module("langchain_core.runnables")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    batches: list[dict[str, Any]] = []
    lock = Lock()

    class Sink:
        runs_inline = True

        def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
            with lock:
                batches.append({"task_id": task_id, "steps": steps})
            return True

        def shutdown(self, timeout: float = 5.0) -> None:
            pass

    client = kyvvu.Kyvvu(agent_id="status-tasks", api_key="", policies=[], log_location="none")
    client.runner._exporters.append(Sink())
    handler = handler_type(client)
    barrier = Barrier(2)

    def operation(value: str) -> str:
        """Return a local value, pausing concurrent calls together."""
        if value.startswith("thread-"):
            barrier.wait(timeout=10)
        return value

    operation_tool = tools.tool(operation)

    def workflow(value: str, config: Any) -> str:
        return str(operation_tool.invoke({"value": value}, config=config))

    if graph:
        graph_api = import_module("langgraph.graph")
        builder = graph_api.StateGraph(State)

        def node(state: State, config: Any) -> State:
            return {"value": workflow(state["value"], config)}

        # LangGraph selects config injection using the concrete runtime annotation.
        node.__annotations__["config"] = runnables.RunnableConfig
        builder.add_node("operation", node)
        builder.add_edge(graph_api.START, "operation")
        builder.add_edge("operation", graph_api.END)
        application = builder.compile()
    else:
        application = runnables.RunnableLambda(workflow)

    def run(value: str) -> Any:
        argument: Any = {"value": value} if graph else value
        return application.invoke(argument, config={"callbacks": [handler], "run_id": uuid4()})

    try:
        run("first")
        run("second")
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(run, f"thread-{index}") for index in range(2)]
            for future in futures:
                future.result(timeout=20)
        assert client.runner.flush()
        assert not client.active_task_ids, "step 11: a completed framework run left an engine task open"
        assert len(batches) == 4, f"step 11: runs shared or lost tasks: {batches}"
        assert len({batch['task_id'] for batch in batches}) == 4, "step 11: runs shared task identity"
        for batch in batches:
            kinds = [step['kind'] for step in batch['steps']]
            assert kinds[0] == 'task.start' and kinds[-1] == 'task.end', "step 11: lifecycle differs from host run"
            assert 'step.resource' in kinds, "step 11: host operation bypassed the engine"
    finally:
        client.runner.stop()
