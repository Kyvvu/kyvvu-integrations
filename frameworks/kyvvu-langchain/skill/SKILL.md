---
name: langchain
description: Add Kyvvu policy enforcement to LangChain projects; prove a local block
  before connecting to the platform.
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

# Add Kyvvu to LangChain

## Recognise the project

Look for `langchain` or `langchain-core` dependencies, `langchain_core.tools` imports,
Runnable pipelines and callback configuration.

## Install

Install the PyPI release package in the project environment. The version below is the
release version; until publication it may not be available on PyPI.

```sh
uv pip install kyvvu-langchain==2.0.0
```

## Make the first local step block

Import `KyvvuLangChainHandler` from `kyvvu_langchain`, construct it with a `Kyvvu`
client and pass it in the invocation callbacks. Forward the received `RunnableConfig` to
nested tool invocations. Without that propagation, the callback cannot govern the nested
action.

This complete local probe shows the integration points using the packaged example
manifest. Save it as a Python file and run it in the installed environment. It needs no
model account or API key.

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
new task and obtain a new approval for the changed request. Old checkpoints
with boolean answers must also start a new task. Approval uses only public
`interrupt()` values and answers, with no checkpoint reads; async execution,
`durability="exit"` and delayed checkpoint savers are supported.

Install `kyvvu-langchain[approval]` for approval. Plain LangChain callbacks have
no approval pause; this method requires the LangGraph interrupt runtime.

For per-call approval, set `max_steps_since_gate: 1` in the
`step_requires_gate` policy parameters, alongside `gate_kind: human` and the
protected `target_kinds`. Without that bound, a passed gate satisfies later
actions in the same task. The gate's `properties.approved_run_id` identifies the
next captured action's action ID; that property is audit evidence, while the history
bound enforces per-call scope. The completed gate is recorded immediately before
the approved action. Invoke the protected action directly after approval;
request a fresh approval for each subsequent call. This binding relies on the approval being the step directly before its call
in the task's history, so it holds only when approvals and their calls run one
after another. With parallel branches (parallel nodes, `Send` or subgraphs),
another branch's steps can come between them: a correctly approved call may then
be blocked, and an answer to one approval is accepted by another approval with
the same name, question and call. Until the engine can bind a gate to a specific
action, keep approval-protected calls out of parallel branches and give each
approval a distinct name.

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
