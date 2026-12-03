---
name: crewai
description: "Add Kyvvu to a CrewAI crew with Kyvvu's event listener, so every tool call and model call is checked before it runs. Use after the kyvvu-setup skill has chosen this integration, or when the user asks to govern a CrewAI crew with Kyvvu. CrewAI needs Python 3.11 to 3.13."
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

# Add Kyvvu to a CrewAI crew

Kyvvu checks every step the agent takes, before the step runs, against the task history and a set of policies. For CrewAI, Kyvvu is the `KyvvuCrewAIListener`, which uses CrewAI's synchronous before-call hooks and its event bus. The engine runs in the crew's own process. Change only what is needed to connect Kyvvu; do not change what the crew does.

## Recognise the project

Look for the `crewai` dependency and `Agent`, `Crew`, `Task` or Flow objects. Find the
entry point that calls the crew kickoff.

## 1. Install

Detect the package manager from the lock file and install the PyPI release package in the project environment:

```sh
uv pip install kyvvu-crewai==2.0.0
```

## 2. Connect

Create the `Kyvvu` client, create the listener, and start the crew through the listener rather than calling `crew.kickoff()` directly. Use the explicit local identity and packaged manifest in the probe for a first run with no account or network. Registration is for platform mode.

The listener owns the crew's task and refuses to start inside an active one. A blocked call stops the crew; the engine records the blocked step and the listener closes the task with `task.error`. `listener.is_blocked` is then `True`, and `listener.blocked_exception` holds the original block for callers.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

Save the complete probe below as a Python file and run it in the installed environment. It needs no model account or API key.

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

## 3. Tools

The CrewAI template maps each tool call to a behavior before CrewAI runs the tool. To see the mapping, and to declare what a tool does so a policy can act on it:

```text
kyvvu template show crewai
```

Use CrewAI's sanitized tool names in `declared_tools`, `read_only_tools` and `write_tools`. Classify tools with data or trust properties in the read/write lists so the integration can determine their verbs.

A custom template must still cover `crew_kickoff_started`, `crew_kickoff_completed` and `crew_kickoff_failed`.

## 4. Show a blocked step

Import `KyvvuCrewAIListener` from `kyvvu_crewai`, construct it with a `Kyvvu` client and
replace `crew.kickoff()` with `listener.kickoff(crew)`. Keep the listener alive for the
run. The wrapper propagates policy blocks before tool execution. Use the supported
CrewAI version range in `integration.yaml`.

With a policy that blocks sending personal data to an outside address, have an agent in the crew read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the listener stops the step before `send_email` runs. The send never runs, and `listener.is_blocked` is `True`.

## 5. Check

With the optional platform CLI installed in the same environment, run `kyvvu doctor`. The offline probe and package tests below work with the integration alone.

Then run the crew once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.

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

For per-call approval, set `bind: action` in the `step_requires_gate`
policy parameters with `gate_kind: human` and the protected `target_kinds`.
Every governed call has a non-empty `properties.call_id`; its passed human gate
records the same value in `properties.approves`. The engine checks that equality,
so another branch's approval cannot authorize this call. Parallel nodes, `Send`,
subgraphs and asynchronous tasks may interleave without borrowing approval.
Request a fresh approval for each call. CrewAI hook contexts keep approvals
separate even when asynchronous tasks ask identical questions.

For final-response blocks, only `listener.kickoff(crew)` raises CrewAI's
`HookAborted` to the caller, with the original `KyvvuBlockedError` as its cause.
Direct `crew.kickoff()` collects completion-listener exceptions and can return
the blocked answer. Kyvvu still records `task.error`, never `task.end`, and
exposes `listener.is_blocked` and `listener.blocked_exception`; discard that
returned answer. Completion-listener exceptions cannot change the direct kickoff return path.

Policy evaluation requires the complete mapped input and properties within the shared 262,144-byte payload budget (UTF-8 bytes plus container entries). If mapping has truncated either field, dispatch is denied before execution; the bounded trace copy is never used as policy input. Mapping conditions still inspect the full event.

Tool capture previews policies before validation. Final dispatch evaluates and stages the validated arguments as one action, preserving the call identity and approval window. Changed arguments retain `properties.original_input` as provenance on that action; no superseded action is inserted into history.
