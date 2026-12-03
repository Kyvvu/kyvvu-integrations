---
name: decorator
description: "Add Kyvvu to a plain-Python agent with the `@kv.step` decorator, so every decorated action is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a Python agent that has its own tool functions with Kyvvu."
kind: framework
framework: Python decorators
recognition:
  dependencies:
  - kyvvu
  files:
  - pyproject.toml
  imports:
  - kyvvu
  patterns:
  - '@client.step'
  - def tool
---

# Add Kyvvu to a Python agent with the decorator

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For plain Python, you wrap each action in the `@kv.step` decorator from the `kyvvu` client. The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does.

## Recognise the project

Use for Python functions that perform tool actions, including projects with no agent
framework. Look for callable tools and side-effect boundaries; existing Kyvvu projects
import `Kyvvu` from `kyvvu`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu==2.0.0
```

## 2. Connect

Create the `Kyvvu` client, then decorate each action the agent takes. Declare the action kind, and a verb for resource calls, so a policy can match it.

Create the client with an `agent_id` and the names of the tools it may call. The explicit empty API key and packaged manifest in the probe select a local run with no account or network.

Open a task around the run with `kv.start_task()` and `kv.end_task()`; each decorated call in it becomes a step the engine checks before the body runs. The decorator reads the call arguments, so a policy can act on them.

Do not decorate a tool that a framework handler already records (it would record the call twice and raises `KyvvuConfigError`); decorate a helper the tool calls instead. Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key.

```python
"""Allow a declared read, then block an undeclared tool before its body runs."""
from importlib.resources import files

from kyvvu import Kyvvu, KyvvuBlockedError

def run() -> list[str]:
    executed: list[str] = []
    client = Kyvvu(
        api_key="", agent_id="offline-decorator", log_location="none",
        policy_file=str(files("kyvvu") / "manifests/example.yaml"),
        declared_tools=["read_record"],
    )

    @client.step(kind="step.resource", verb="GET")
    def read_record() -> str:
        executed.append("read_record")
        return "local record"

    @client.step(kind="step.resource", verb="GET")
    def read_payroll() -> str:
        executed.append("read_payroll")
        return "payroll"

    try:
        client.start_task()
        read_record()
        try:
            read_payroll()
        except KyvvuBlockedError as exc:
            client.error_task(error=exc)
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

## 3. Properties

A policy often depends on what an action does. If an action reads personal data, record it, so a policy can act on it, by passing `properties={"data": {"classification": "personal"}}` to its `step.resource` GET decorator.

The decorator's arguments supply the action annotation. The bundled `decorator` behavior template maps those annotations and task boundaries. A custom template replaces it and must cover `task.start`, `task.end`, `task.error` and `task.idle`.

## 4. Show a blocked step

Create one `Kyvvu` client, decorate each governed function with `client.step`, and
bracket a workflow with `start_task()` and `end_task()`. Keep the actual operation
inside the decorated body. The decorator is distributed as `kyvvu`, not `kyvvu-
decorator`.

With the example manifest, an ungated `step.exec` is blocked. Declare `run_script` in `declared_tools`, decorate it with `ActionKind.step_exec`, and call it with no preceding `step.gate`: the engine returns block and the decorator raises `KyvvuBlockedError` instead of running the function. A gate-only refusal can be resolved by a passing gate and retry. A hard denial is retained and closes the task as `task.error`.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe and package tests below work with the integration alone.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-decorator python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-decorator pytest tests/ -q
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

For per-call human approval, use `step_requires_gate` with `gate_kind: human` and `bind: action`. Record the protected call's non-empty `properties.call_id` on the passed gate as `properties.approves`. The engine requires equality, so another call cannot borrow that approval. A declared call ID is single-use within a task; calls without one receive a unique ID.

| Field | Meaning |
| --- | --- |
| Policy `bind: action` | Requires approval of this call. |
| Action `properties.call_id` | Identifies the protected invocation. |
| Gate `properties.approves` | Names the call this human gate approves. |
| Gate `output.decision` | Must be `pass`; a denied gate does not authorize the call. |

Never add a dependency on or import `kyvvu-cli` inside this integration, including its
tests. The host CLI is optional operator tooling; integrations use the engine and expose
plain diagnostic data. Never put secrets in source code, manifests, example output or
committed settings. Do not copy the CLI credential file into an integration. Keep policy
evaluation before the action body and propagate a block instead of catching it and
continuing. The bundled manifest is a first enforcement check; review policies and host
event coverage for the real project.

The decorator retains a hard policy denial even if application code or a
host fallback catches `KyvvuBlockedError`. Close with `kv.error_task(error=exc)`;
`kv.end_task()` instead records `task.error` and raises the retained denial.
A gate-only refusal may still be resolved by approval and a retry.

Kyvvu guarantees that the callable it directly wraps receives exactly the
arguments Kyvvu evaluated. Input transformers inside that callable are part of
the governed body. A declared `call_id` may be used only once per task; reuse
denies the invocation. Calls without a declared ID receive a unique ID.

When stacking input-transforming decorators, place Kyvvu innermost, next to the
function body, so it checks the transformed arguments. For example,
`@validate_call` must appear above `@kv.step(...)`. Kyvvu rejects a known
Pydantic validation wrapper in the opposite order. After a caught hard block,
`kv.end_task()` records `task.error` and raises the retained denial.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.
