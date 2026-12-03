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

## Recognise the project

Look for the `langgraph` dependency, `StateGraph` or `ToolNode` imports and compiled
graphs invoked with a state object.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-langgraph==2.0.0
```

## 2. Connect

Create the `Kyvvu` client, create the handler from its own package, and pass the handler to the compiled graph through `config["callbacks"]`. Use the explicit local identity and packaged manifest in the probe for a first run with no account or network. Registration is for platform mode.

The handler opens the task when the graph run starts and ends it when the run finishes, so one invocation is one task — the whole graph, not one task per node. Each tool call and model call becomes a step the engine checks before it runs. Do not wrap it in an explicit `kv.start_task()`.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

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

## 3. Tools

The handler shares the LangChain tool declarations, templates and callback behavior; see the `kyvvu-langchain` skill for declaring a tool's attributes and for a custom template. To see the mapping LangGraph uses:

```text
kyvvu template show langgraph
```

## 4. Show a blocked step

Import `KyvvuLangGraphHandler` from `kyvvu_langgraph` and pass it in the compiled graph
invocation callbacks. Forward `RunnableConfig` from nodes to tool invocations. Classify
read and write tools on the client so the manifest can block a write.

With a policy that blocks sending personal data to an outside address, make the graph read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the handler raises `KyvvuBlockedError` before the tool runs. The tool never runs. A hard denial is retained; root completion records `task.error` and raises the original block.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe and package tests below work with the integration alone.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-langgraph python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-langgraph pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: write_record (body did not run)`. The
manifest blocks resource writes. The example asserts that only the allowed body ran.

## Move to the platform

Use the separately installed host CLI command `kyvvu connect` to obtain an agent API
key. Supply it through `KV_API_KEY` from your environment or secret manager. The default
API URL is `https://platform.kyvvu.com`. Registration does not assign a manifest: select
policies for the registered agent in the platform.

For the client in the probe, remove the explicit empty `api_key`, local `agent_id`,
`policy_file` and `log_location="none"`. Let the engine read `KV_API_KEY`, use a stable
`agent_key`, and call `client.register_agent(name="Project agent")` before starting work. Keep the
same decorators, handler or listener. Registration returns the platform agent identity.
Re-run a controlled allowed and blocked step against the assigned policies.

## Boundaries

Never add a dependency on or import `kyvvu-cli` inside this integration, including its
tests. The host CLI is optional operator tooling; integrations use the engine and expose
plain diagnostic data. Never put secrets in source code, manifests, example output or
committed settings. Do not copy the CLI credential file into an integration. Keep policy
evaluation before the action body and propagate a block instead of catching it and
continuing. The bundled manifest is a first enforcement check; review policies and host
event coverage for the real project.

When implementing approval or handling a block:

For checkpointed human approval, call `handler.approval("Perform this operation?")`
inside an agent node before its protected operation. The host interrupts first.
Import `approval_answer` from `kyvvu_langchain` (also exported by
`kyvvu_langgraph`), then resume with
`Command(resume=approval_answer(paused["__interrupt__"][0].value, True))`
from `langgraph.types`; pass `False` to deny. For multiple pending interrupts,
resume by ID: `Command(resume={item.id: approval_answer(item.value, True)})`.
The helper returns `{"kyvvu_approval": <request token>, "approved": bool}`.
Only an answer echoing the current request token records a completed human gate.
Bare booleans, mismatched tokens and non-boolean decisions raise `ValueError`
before authorisation. An answer to an unrelated native interrupt is refused.

The interrupt value contains `kind: kyvvu.approval`, `kyvvu_approval` (a stable
SHA-256 token), the gate name, human-readable question, and optional call
fingerprint. The token binds the name, question and fingerprint. Changing any
of these during resumption refuses the old answer. After a mismatch, start a
new task and obtain a new approval for the changed request. A checkpoint with a bare boolean answer requires a new task. Approval uses only public
`interrupt()` values and answers, with no checkpoint reads; async execution,
`durability="exit"` and delayed checkpoint savers are supported.

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
A governed call uses the model's tool-call ID when present, otherwise the
LangChain run ID. Child runnables share approval occurrence counters within
their node execution, including when a parent invokes the same child again.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. LangGraph checkpoints a unique request
occurrence, so identical questions in different branches accept different answers.

LangGraph checkpoints approval answers, so resumption also works with a fresh
handler. Resuming a node replays its code from the beginning, including calls
before later interrupts. Each re-executed call runs and records a new step with
one completed gate immediately before it; the handler does not deduplicate
side effects or trace records across invocations. Keep approval and call order
stable during resumption because LangGraph matches answers by interrupt order.
Put each approval and its protected operation together in a separate
checkpointed node or LangGraph task to avoid replaying that pair.

If a host recovery path such as `with_fallbacks` catches a hard block, the
handler retains it. When the root run completes, the handler records `task.error`
and raises the original `KyvvuBlockedError` from the root completion callback,
so a normal `invoke()` raises even if an inner fallback produced a result.
`handler.is_blocked` and `handler.blocked_exception` expose the retained block;
they reset when a new root task starts. Recovery outside the root invocation can
still catch that exception; callers must treat the retained block as failure.
The blocked action's body never runs. LangGraph's
`ToolNode(handle_tool_errors=True)` can turn the inner denial into an error
`ToolMessage`; the root completion still records `task.error` and raises.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.

Tool capture previews policies before validation. Final dispatch evaluates and stages the validated arguments as one action, preserving the call identity and approval window. Changed arguments retain `properties.original_input` as provenance on that action; no superseded action is inserted into history.
