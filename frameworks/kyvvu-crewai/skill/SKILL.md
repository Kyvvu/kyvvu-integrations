---
name: crewai
description: Add Kyvvu policy enforcement to CrewAI projects; prove a local block
  before connecting to the platform.
kind: framework
framework: CrewAI
recognition:
  dependencies:
  - crewai
  imports:
  - crewai
  patterns:
  - Agent(
  - Crew(
  - Task(
  - crew.kickoff
---

# Add Kyvvu to CrewAI

## Recognise the project

Look for the `crewai` dependency and `Agent`, `Crew`, `Task` or Flow objects. Find the
entry point that calls the crew kickoff.

## Install

Install the PyPI release package in the project environment. The version below is the
release version; until publication it may not be available on PyPI.

```sh
uv pip install kyvvu-crewai==2.0.0
```

## Make the first local step block

Import `KyvvuCrewAIListener` from `kyvvu_crewai`, construct it with a `Kyvvu` client and
replace `crew.kickoff()` with `listener.kickoff(crew)`. Keep the listener alive for the
run. The wrapper propagates policy blocks before tool execution. Use the supported
CrewAI version range in `integration.yaml`.

This complete local probe shows the integration points using the packaged example
manifest. Save it as a Python file and run it in the installed environment. It needs no
model account or API key.

```python
"""Run a real CrewAI crew with a scripted local model and the bundled manifest."""
import os
from importlib.resources import files
from typing import Any
from tempfile import TemporaryDirectory

# CrewAI telemetry is optional and is disabled for this offline example.
os.environ["CREWAI_DISABLE_TELEMETRY"] = "false"
os.environ["OTEL_SDK_DISABLED"] = "true"

from crewai import Agent, Crew, Task
from crewai.events.types.llm_events import LLMCallType
from crewai.hooks import HookAborted
from crewai.llms.base_llm import BaseLLM, llm_call_context
from crewai.tools import tool

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener


class LocalModel(BaseLLM):
    """Choose two tools deterministically, without an external model account."""

    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages, from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            name = "read_record" if self.calls == 0 else "read_payroll"
            self.calls += 1
            response = f'Thought: read a record\nAction: {name}\nAction Input: {{"query": "local"}}'
            self._emit_call_completed_event(
                response, call_type=LLMCallType.LLM_CALL,
                from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            return response


def _run() -> list[str]:
    executed: list[str] = []

    @tool("read_record")
    def read_record(query: str) -> str:
        """Read a local record."""
        executed.append("read_record")
        return "local record"

    @tool("read_payroll")
    def read_payroll(query: str) -> str:
        """Read payroll."""
        executed.append("read_payroll")
        return "payroll"

    client = Kyvvu(
        framework="crewai",
        api_key="", agent_id="offline-crewai", log_location="none",
        policy_file=str(files("kyvvu_crewai") / "manifests/example.yaml"),
        declared_tools=["read_record"], read_only_tools=["read_record", "read_payroll"],
    )
    agent = Agent(
        role="Reader", goal="Read local records", backstory="An offline example",
        llm=LocalModel(model="local"), tools=[read_record, read_payroll],
        max_iter=3, verbose=False,
    )
    crew = Crew(
        agents=[agent], verbose=False,
        tasks=[Task(description="Read the records", expected_output="Records", agent=agent)],
    )
    listener = KyvvuCrewAIListener(client)
    try:
        listener.kickoff(crew)
    except HookAborted:
        print("ALLOWED: read_record")
        print("BLOCKED: read_payroll (body did not run)")
    else:
        raise AssertionError("the example manifest must block the undeclared tool")
    finally:
        client.runner.stop()
    if executed != ["read_record"]:
        raise AssertionError(f"unexpected tool execution: {executed}")
    return executed


def run() -> list[str]:
    with TemporaryDirectory(prefix="kyvvu-crewai-example-") as directory:
        os.environ["CREWAI_STORAGE_DIR"] = directory
        return _run()


if __name__ == "__main__":
    run()
```

## Run the example and tests

From a checkout of `kyvvu-integrations` with the workspace test extras installed, run:

```sh
uv run --no-sync --directory frameworks/kyvvu-crewai python examples/offline.py
uv run --no-sync --directory frameworks/kyvvu-crewai pytest tests/ -q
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

For per-call approval, set `max_steps_since_gate: 1` in the
`step_requires_gate` policy parameters, alongside `gate_kind: human` and the
protected `target_kinds`. Without that bound, a passed gate satisfies later
actions in the same task. The gate's `properties.approved_run_id` identifies the
approved call's action ID; that property is audit evidence, while the history
bound enforces per-call scope. The completed gate is recorded immediately before
the approved action. Invoke the protected action directly after approval;
request a fresh approval for each subsequent call. This binding relies on the approval being the step directly before its call
in the task's history, so it holds only when approvals and their calls run one
after another. With parallel branches (tasks run with `async_execution`),
another branch's steps can come between them: a correctly approved call may then
be blocked, and an answer to one approval is accepted by another approval with
the same name, question and call. Until the engine can bind a gate to a specific
action, keep approval-protected calls out of parallel branches and give each
approval a distinct name.

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.
