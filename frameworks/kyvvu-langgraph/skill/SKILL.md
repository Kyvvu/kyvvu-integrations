---
name: langgraph
description: "Add Kyvvu to a LangGraph agent with Kyvvu's graph callback handler, so every tool call and model call in a graph run is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a LangGraph agent with Kyvvu. For a plain LangChain agent, use the kyvvu-langchain skill instead."
kind: framework
framework: LangGraph
recognition:
  dependencies:
  - langgraph
  imports:
  - langgraph.graph
  patterns:
  - StateGraph
  - ToolNode
  - graph.compile
---

# Add Kyvvu to a LangGraph agent

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For LangGraph, Kyvvu is the `KyvvuLangGraphHandler`, which extends the LangChain handler with graph node metadata, checkpointer thread identifiers and interrupt recording. The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does.

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-langgraph==2.0.1
```

## 2. Connect

Create the `Kyvvu` client, create the handler from its own package, and pass the handler to the compiled graph through `config["callbacks"]`. Use the explicit local identity and packaged manifest in the probe for a first run with no account or network. Registration is for platform mode.

The handler opens the task when the graph run starts and ends it when the run finishes, so one invocation is one task — the whole graph, not one task per node. Each tool call and model call becomes a step the engine checks before it runs. Do not wrap it in an explicit `kv.start_task()`.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/.

## 3. Tools

The handler shares the LangChain tool declarations, templates and callback behavior; see the `kyvvu-langchain` skill for declaring a tool's attributes and for a custom template. To see the mapping LangGraph uses:

```text
kyvvu template show langgraph
```

## 4. Show a blocked step

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key.

```python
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
        framework="langgraph",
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
```

With a policy that blocks sending personal data to an outside address, make the graph read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the handler raises `KyvvuBlockedError` before the tool runs.

See the [langgraph integration](https://docs.kyvvu.com/integrations/langgraph/#decisions-that-cannot-be-enforced-and-fallback-behavior) for approval, block recovery and input enforcement.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe works with the integration alone.

See the [langgraph example](https://docs.kyvvu.com/integrations/langgraph/#example) and confirm one step was blocked with the policy that blocked it.
