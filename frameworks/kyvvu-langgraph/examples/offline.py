"""Run a real LangGraph graph locally; block a write before its body runs."""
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
    """Return executed tool names; the write must never appear."""
    executed: list[str] = []

    @tool
    def read_record() -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool
    def write_record() -> str:
        """Write a local record."""
        executed.append("write_record")
        return "written"

    manifest = resources.files("kyvvu_langgraph") / "manifests/example.yaml"
    client = Kyvvu(
        api_key="", agent_id="offline-langgraph",
        policy_file=str(manifest), log_location="none",
        read_only_tools=["read_record"], write_tools=["write_record"],
    )
    handler = KyvvuLangGraphHandler(client)

    def read(state: State, config: RunnableConfig) -> State:
        return {"value": read_record.invoke({}, config=config)}

    def write(state: State, config: RunnableConfig) -> State:
        return {"value": write_record.invoke({}, config=config)}

    graph = StateGraph(State)
    graph.add_node("read", read)
    graph.add_node("write", write)
    graph.add_edge(START, "read")
    graph.add_edge("read", "write")
    graph.add_edge("write", END)
    try:
        graph.compile().invoke({"value": ""}, config={"callbacks": [handler]})
    except KyvvuBlockedError:
        print("ALLOWED: read_record")
        print("BLOCKED: write_record (body did not run)")
    else:
        raise AssertionError("the example manifest must block the write")
    if executed != ["read_record"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


if __name__ == "__main__":
    run()
