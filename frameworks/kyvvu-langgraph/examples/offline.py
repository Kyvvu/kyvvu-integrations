"""Run a real LangGraph graph locally; block deleting before its body runs."""
from importlib import resources
from typing import TypedDict

from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langgraph import KyvvuLangGraphHandler


class State(TypedDict):
    value: str


def run() -> list[str]:
    """Return executed tool names; the delete must never appear."""
    executed: list[str] = []

    @tool
    def read_record() -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool
    def delete_record() -> str:
        """Delete a local record."""
        executed.append("delete_record")
        return "deleted"

    manifest = resources.files("kyvvu_langgraph") / "manifests/example.yaml"
    client = Kyvvu(
        api_key="", agent_id="offline-langgraph",
        policy_file=str(manifest), log_location="none",
    )
    handler = KyvvuLangGraphHandler(client)

    def read(state: State, config: RunnableConfig) -> State:
        return {"value": read_record.invoke({}, config=config)}

    def delete(state: State, config: RunnableConfig) -> State:
        return {"value": delete_record.invoke({}, config=config)}

    graph = StateGraph(State)
    graph.add_node("read", read)
    graph.add_node("delete", delete)
    graph.add_edge(START, "read")
    graph.add_edge("read", "delete")
    graph.add_edge("delete", END)
    try:
        graph.compile().invoke({"value": ""}, config={"callbacks": [handler]})
    except KyvvuBlockedError:
        print("ALLOWED: read_record")
        print("BLOCKED: delete_record (body did not run)")
    else:
        raise AssertionError("the example manifest must block deleting without an approval")
    if executed != ["read_record"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


if __name__ == "__main__":
    run()
