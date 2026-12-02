---
name: decorator
description: Add Kyvvu policy enforcement to Python decorators projects; prove a local
  block before connecting to the platform.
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

# Add Kyvvu to Python decorators

## Recognise the project

Use for Python functions that perform tool actions, including projects with no agent
framework. Look for callable tools and side-effect boundaries; existing Kyvvu projects
import `Kyvvu` from `kyvvu`.

## Install

Install the PyPI release package in the project environment. The version below is the
release version; until publication it may not be available on PyPI.

```sh
uv pip install kyvvu==2.0.0
```

## Make the first local step block

Create one `Kyvvu` client, decorate each governed function with `client.step`, and
bracket a workflow with `start_task()` and `end_task()`. Keep the actual operation
inside the decorated body. The decorator is distributed as `kyvvu`, not `kyvvu-
decorator`.

This complete local probe shows the integration points using the packaged example
manifest. Save it as a Python file and run it in the installed environment. It needs no
model account or API key.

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
