"""What the shipped manifests do with real tools in a real graph."""
from __future__ import annotations

from importlib.resources import files
from typing import Any, TypedDict

import pytest
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.graph import START, StateGraph

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langgraph import KyvvuLangGraphHandler

MANIFESTS = files("kyvvu_langgraph") / "manifests"
PUBLISH = "Only the publish node may change something"
SANDBOX = "Only the sandbox node may run code"


class State(TypedDict):
    value: str


def run(manifest: str, node: str, tool: str, approve: bool = False) -> str:
    """Call one tool in one node. Return the policy that blocked it, or "" when its body ran."""
    ran: list[str] = []
    governed = StructuredTool(
        name=tool, description="Run.", func=lambda **values: ran.append(tool),
        args_schema={"type": "object", "properties": {"text": {}}},
    )
    kv = Kyvvu(api_key="", agent_id="manifests", log_location="none", policy_file=str(MANIFESTS / manifest))

    def call(state: State, config: RunnableConfig) -> Any:
        if approve:
            kv.add_step("step.gate", "approval", properties={"kind": "human"}, output={"decision": "pass"})
        governed.invoke({"text": "ls"}, config=config)
        return state

    graph = StateGraph(State)
    graph.add_node(node, call)
    graph.add_edge(START, node)
    try:
        graph.compile().invoke({"value": ""}, config={"callbacks": [KyvvuLangGraphHandler(kv)]})
    except KyvvuBlockedError as error:
        assert ran == []
        return next(policy.name for policy in error.result.policies if policy.violated)
    finally:
        kv.runner.stop()
    assert ran == [tool]
    return ""


@pytest.mark.parametrize(("tool", "policy"), [
    ("get_order", ""), ("send_email", ""),
    ("delete_customer", "Deleting needs an approval"), ("terminal", "Running code needs an approval"),
])
def test_the_example(tool: str, policy: str) -> None:
    assert run("example.yaml", "agent", tool) == policy
    assert run("example.yaml", "agent", tool, approve=True) == ""


@pytest.mark.parametrize(("node", "tool", "policy"), [
    ("plan", "get_order", ""), ("plan", "create_page", PUBLISH), ("plan", "update_page", PUBLISH),
    ("plan", "delete_page", PUBLISH), ("publish", "create_page", ""), ("publish", "delete_page", ""),
    ("plan", "terminal", SANDBOX), ("publish", "terminal", SANDBOX), ("sandbox", "terminal", ""),
    ("sandbox", "create_page", PUBLISH),
])
def test_node_permissions(node: str, tool: str, policy: str) -> None:
    assert run("node-permissions.yaml", node, tool) == policy
