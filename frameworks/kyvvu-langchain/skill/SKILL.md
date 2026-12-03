---
name: langchain
description: "Add Kyvvu to a LangChain agent with Kyvvu's callback handler, so every tool call is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a LangChain agent with Kyvvu. For a LangGraph agent, use the kyvvu-langgraph skill instead."
kind: framework
framework: LangChain
recognition:
  dependencies:
  - langchain
  - langchain-core
  imports:
  - langchain_core
  patterns:
  - Runnable
  - '@tool'
  - callbacks
---

# Add Kyvvu to a LangChain agent

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For LangChain, Kyvvu is a callback handler that you pass where the agent is invoked. The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does. For a LangGraph agent, use the `kyvvu-langgraph` skill instead.

## Recognise the project

Look for `langchain` or `langchain-core` dependencies, `langchain_core.tools` imports,
Runnable pipelines and callback configuration.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-langchain==2.0.0
```

## 2. Connect

Create the `Kyvvu` client, create the handler, and pass the handler wherever the agent is invoked.

Create the client with an explicit local `agent_id`, no API key and the packaged example manifest, as in the probe. The first run needs no account and sends nothing to Kyvvu.

Pass the handler at the point where the agent runs through `config={"callbacks": [handler]}`, as in the probe.

The handler opens a task when the run starts and ends it when the run finishes, so one `invoke` is one task. Each tool call and model call in that run becomes a step that the engine checks before it runs.

For a LangGraph graph, use the `kyvvu-langgraph` skill and its `KyvvuLangGraphHandler` instead.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key.

```python
"""Real LangChain tools, no model or network: block an undeclared tool."""
from importlib.resources import files

from langchain_core.tools import tool
from langchain_core.runnables import RunnableConfig, RunnableLambda

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler

def run() -> list[str]:
    executed: list[str] = []

    @tool
    def read_record() -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool
    def read_payroll() -> str:
        """Read payroll."""
        executed.append("read_payroll")
        return "payroll"

    client = Kyvvu(
        framework="langchain",
        api_key="", agent_id="offline-langchain", log_location="none",
        policy_file=str(files("kyvvu_langchain") / "manifests/example.yaml"),
        declared_tools=["read_record"],
    )
    handler = KyvvuLangChainHandler(client)
    def workflow(value: None, config: RunnableConfig) -> str:
        read_record.invoke({}, config=config)
        return read_payroll.invoke({}, config=config)

    try:
        try:
            RunnableLambda(workflow).invoke(None, config={"callbacks": [handler]})
        except KyvvuBlockedError:
            print("ALLOWED: read_record")
            print("BLOCKED: read_payroll (body did not run)")
        else:
            raise AssertionError("the example manifest must block the undeclared tool")
        if executed != ["read_record"]:
            raise AssertionError(f"unexpected tool execution: {executed}")
    finally:
        client.runner.stop()
    return executed

if __name__ == "__main__":
    run()
```

## 3. Tools

The LangChain template maps each tool call to an AAG step. By default a tool call becomes a `step.resource`; the engine checks it against the policies before LangChain runs the tool. To see the current mapping:

```text
kyvvu template show langchain
```

A policy often depends on what a tool does. If a tool reads personal data, say so, so a policy can act on it. Add a rule for that tool before `tool_default` in a copy of the bundled template, then pass the complete template to the handler:

```yaml
# Rule to prepend inside the copied template's rules list
- id: read_customer
  match:
    event: on_tool_start
    name_pattern: "^read_customer$"
  behavior:
    kind: step.resource
    verb: GET
    step_name: "{{ name }}"
    properties:
      data:
        classification: personal
```

Declare classified tools in `read_only_tools` or `write_tools` on the client. Those declarations determine tool verbs and take precedence over the template verb.

See [references/custom-template.md](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/skill/references/custom-template.md) for loading a custom template and for template loading and match fields.

## 4. Show a blocked step

Import `KyvvuLangChainHandler` from `kyvvu_langchain`, construct it with a `Kyvvu`
client and pass it in the invocation callbacks. Forward the received `RunnableConfig` to
nested tool invocations. Without that propagation, the callback cannot govern the nested
action.

With a policy that blocks sending personal data to an outside address, make the agent read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the handler raises `KyvvuBlockedError` inside `on_tool_start`. The `send_email` tool never runs. A hard denial is retained; root completion records `task.error` and raises the original block. A gate-only refusal can be resolved by approval and retry. A worked example is in [references/blocked-step.md](https://github.com/Kyvvu/kyvvu-integrations/blob/main/frameworks/kyvvu-langchain/skill/references/blocked-step.md).

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe and package tests below work with the integration alone.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-langchain python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-langchain pytest tests/ -q
```

Expect `ALLOWED: read_record` and `BLOCKED: read_payroll (body did not run)`. Only
`read_record` is declared; the manifest blocks the undeclared tool. The example asserts
that only the allowed body ran.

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

Install `kyvvu-langchain[approval]` for approval. Plain LangChain callbacks have
no approval pause; this method requires the LangGraph interrupt runtime.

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
