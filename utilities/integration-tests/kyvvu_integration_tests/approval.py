"""Exercise checkpointed human approval through the host's interrupt/resume API."""
from __future__ import annotations

from importlib import import_module
from typing import Any, TypedDict
from uuid import uuid4
import warnings


class State(TypedDict):
    value: str


def check_framework_approval(*, graph: bool, approved: bool) -> None:
    kyvvu = import_module("kyvvu")
    module = import_module("kyvvu_langgraph" if graph else "kyvvu_langchain")
    handler_type = module.KyvvuLangGraphHandler if graph else module.KyvvuLangChainHandler
    graph_api = import_module("langgraph.graph")
    graph_types = import_module("langgraph.types")
    checkpoint = import_module("langgraph.checkpoint.memory")
    tools = import_module("langchain_core.tools")
    runnables = import_module("langchain_core.runnables")
    models = import_module("langchain_core.language_models.fake")
    engine = import_module("kyvvu_engine")
    bodies: list[str] = []
    exported: list[dict[str, Any]] = []

    class Sink:
        runs_inline = True

        def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
            exported.extend(steps)
            return True

        def shutdown(self, timeout: float = 5.0) -> None:
            pass

    client = kyvvu.Kyvvu(agent_id="approval-test", api_key="", log_location="none", policies=[
        {"name": "Human approval", "rule_type": "step_requires_gate", "severity": "critical",
         "enforcement_point": "step_execution", "params": {"target_kinds": ["step.resource"], "gate_kind": "human"}},
        {"name": "Model warning", "rule_type": "not", "severity": "low", "enforcement_point": "step_execution",
         "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.model"}}}},
    ])
    client.runner._exporters.append(Sink())
    handler = handler_type(client)

    def operation(value: str) -> str:
        """Perform a protected local operation."""
        bodies.append(value)
        return value

    operation_tool = tools.tool(operation)
    model = models.FakeListLLM(responses=["local"])

    def node(state: State, config: Any) -> State:
        model.invoke("local", config=config)
        handler.approval("Perform the operation?")
        return {"value": operation_tool.invoke({"value": state["value"]}, config=config)}

    node.__annotations__["config"] = runnables.RunnableConfig
    builder = graph_api.StateGraph(State)
    builder.add_node("operation", node)
    builder.add_edge(graph_api.START, "operation")
    builder.add_edge("operation", graph_api.END)
    application = builder.compile(checkpointer=checkpoint.InMemorySaver())
    config = {"configurable": {"thread_id": str(uuid4())}, "callbacks": [handler]}
    try:
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            interrupted = application.invoke({"value": "local"}, config=config)
            assert interrupted.get("__interrupt__"), "step 10: host did not ask for approval"
            assert not bodies, "step 10: operation ran before approval"
            try:
                answer = module.approval_answer(interrupted["__interrupt__"][0].value, approved)
                application.invoke(graph_types.Command(resume=answer), config=config)
            except engine.KyvvuBlockedError:
                assert not approved, "step 10: a passed native approval did not clear the gate"
            else:
                assert approved, "step 10: denial did not raise from the protected host call"
            assert any("Policy warning" in str(item.message) for item in caught), "step 10: warning was lost"
        assert bodies == (["local"] if approved else []), "step 10: decision did not control the tool body"
        client.runner.flush()
        gates = [step for step in exported if step["kind"] == "step.gate"]
        assert any(step.get("output", {}).get("decision") == ("pass" if approved else "deny") for step in gates)
    finally:
        client.runner.stop()
