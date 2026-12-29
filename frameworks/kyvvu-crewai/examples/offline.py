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
