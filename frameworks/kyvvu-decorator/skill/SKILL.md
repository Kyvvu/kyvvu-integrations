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

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For plain Python, you wrap each action in the `@kv.step` decorator from the decorator integration (`kyvvu`). The engine runs in the agent's own process. Change only what is needed to connect Kyvvu; do not change what the agent does.

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu==2.0.0
```

## 2. Connect

Create the `Kyvvu` client, then decorate each action the agent takes. Declare the action kind, and a verb for resource calls, so a policy can match it.

Create the `Kyvvu` client with an `agent_id` and the names of the tools it may call. The explicit empty API key and packaged manifest in the probe select a local run with no account or network.

Open a task around the run with `kv.start_task()` and `kv.end_task()`; each decorated call in it becomes a step the engine checks before the body runs. The decorator reads the call arguments, so a policy can act on them.

Do not decorate a tool that a framework handler already records (it would record the call twice and raises `KyvvuConfigError`); decorate a helper the tool calls instead. Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/.

## 3. Properties

A policy often depends on what an action does. If an action reads personal data, record it, so a policy can act on it, by passing `properties={"data": {"classification": "personal"}}` to its `step.resource` GET decorator.

The decorator's arguments supply the action annotation. The bundled `decorator` behavior template maps those annotations and task boundaries. A custom template replaces it and must cover `task.start`, `task.end`, `task.error` and `task.idle`.

## 4. Show a blocked step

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

With the example manifest, an ungated `step.exec` is blocked. Declare `run_script` in `declared_tools`, decorate it with `ActionKind.step_exec`, and call it with no preceding `step.gate`: the engine returns block and the decorator raises `KyvvuBlockedError` instead of running the function.

See the [decorator integration](https://docs.kyvvu.com/integrations/decorator/#handling-blocks) for approval, block recovery and input enforcement.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe works with the integration alone.

Then run the agent once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.
