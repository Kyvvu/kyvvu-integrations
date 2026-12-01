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
from crewai.hooks import HookAborted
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
