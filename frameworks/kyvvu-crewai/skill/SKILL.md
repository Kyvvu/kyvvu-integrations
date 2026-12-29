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

For the platform commands below, install the CLI separately with
`pip install kyvvu-cli`.

## 1. Install

```sh
uv pip install kyvvu-crewai==2.1.0
```

## 2. Connect

Create the `Kyvvu` client, create the listener, and start the crew through the listener rather than calling `crew.kickoff()` directly. Use the explicit local identity and packaged manifest in the probe for a first run with no account or network. Registration is for platform mode.

Never put an API key in source code, prompts, traces or committed files. Use environment variables, an `.env.example` with the variable names, and a private `.env`.

`kyvvu connect` gets the API key and writes it to `.env`; see https://docs.kyvvu.com/getting-started/connect/.

## 3. Tools

The CrewAI template maps each tool call to a behavior before CrewAI runs the tool. To see the mapping, and to declare what a tool does so a policy can act on it:

```text
kyvvu template show crewai
```

Use CrewAI's sanitized tool names in `declared_tools`, `read_only_tools` and `write_tools`. The template derives the verb from the name of a tool, and these lists take precedence.

A custom template must still cover `crew_kickoff_started`, `crew_kickoff_completed` and `crew_kickoff_failed`.

## 4. Show a blocked step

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
from crewai.llms.base_llm import BaseLLM, llm_call_context
from crewai.tools import tool

from kyvvu import Kyvvu
from kyvvu_crewai import KyvvuCrewAIListener

class LocalModel(BaseLLM):
    """Read a record, try to delete it, and then answer, without an external model account."""

    replies: list[str] = [
        'Thought: read a record\nAction: read_record\nAction Input: {"query": "local"}',
        'Thought: delete it\nAction: delete_record\nAction Input: {"query": "local"}',
        "Thought: the delete needs an approval\nFinal Answer: I read the record and deleted nothing.",
    ]
    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages, from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            response = self.replies[min(self.calls, len(self.replies) - 1)]
            self.calls += 1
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

    @tool("delete_record")
    def delete_record(query: str) -> str:
        """Delete a local record."""
        executed.append("delete_record")
        return "deleted"

    client = Kyvvu(
        framework="crewai",
        api_key="", agent_id="offline-crewai", log_location="none",
        policy_file=str(files("kyvvu_crewai") / "manifests/example.yaml"),
    )
    agent = Agent(
        role="Reader", goal="Read local records", backstory="An offline example",
        llm=LocalModel(model="local"), tools=[read_record, delete_record],
        max_iter=3, verbose=False,
    )
    crew = Crew(
        agents=[agent], verbose=False,
        tasks=[Task(description="Read the records", expected_output="Records", agent=agent)],
    )
    listener = KyvvuCrewAIListener(client)
    try:
        # A delete that only needs an approval does not end the run: the model reads why, and answers.
        listener.kickoff(crew)
    finally:
        client.runner.stop()
    if executed != ["read_record"]:
        raise AssertionError(f"the example manifest must block deleting without an approval: {executed}")
    print("ALLOWED: read_record")
    print("BLOCKED: delete_record (body did not run)")
    return executed

def run() -> list[str]:
    with TemporaryDirectory(prefix="kyvvu-crewai-example-") as directory:
        os.environ["CREWAI_STORAGE_DIR"] = directory
        return _run()

if __name__ == "__main__":
    run()
```

With a policy that blocks sending personal data to an outside address, have an agent in the crew read a customer and then email the summary out. The engine finds the earlier read in the task history, the policy fails, and the listener stops the step before `send_email` runs.

See the [crewai integration](https://docs.kyvvu.com/integrations/crewai/#native-human-approval-before-a-call) for approval, block recovery and input enforcement.

## 5. Check

Then run the crew once and read the output. It is working when the output shows the policies were loaded (a count greater than zero) and shows one step that the engine blocked, with the policy that blocked it.
