"""CrewAI callbacks keep model inputs safe for audit records."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any
from unittest.mock import patch

from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.events.types.llm_events import LLMCallType
from crewai.llms.base_llm import BaseLLM, llm_call_context
from kyvvu import Kyvvu
from kyvvu_engine import ActionKind, KyvvuSettings


ROOT = Path(__file__).resolve().parents[3]


class _AnswerLLM(BaseLLM):
    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            response = "Thought: finished\nFinal Answer: hello"
            self._emit_call_completed_event(
                response,
                call_type=LLMCallType.LLM_CALL,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            return response


def test_governed_crewai_model_call_preserves_captured_input_after_migration(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    agent = Agent(
        role="Writer", goal="Answer", backstory="Scripted test writer",
        llm=_AnswerLLM(model="scripted\nbad"), max_iter=3, verbose=False,
    )
    crew = Crew(
        agents=[agent],
        tasks=[Task(description="Say hello", expected_output="A greeting", agent=agent)],
        verbose=False,
    )
    client = Kyvvu(
        agent_id="crew-capture-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    listener = listener_factory(client)
    with patch.object(client.runner, "evaluate", wraps=client.runner.evaluate) as evaluated:
        result = listener.kickoff(crew)
        assert crewai_event_bus.flush(timeout=10)

    assert "hello" in str(result)
    model_steps = [
        call.args[0] for call in evaluated.call_args_list
        if call.args[0].kind is ActionKind.step_model
    ]
    assert model_steps and all("\n" not in step.step_name for step in model_steps)
    model_inputs = [step.input for step in model_steps]
    assert model_inputs and any(
        value is not None and isinstance(value.get("messages"), str) and value["messages"]
        for value in model_inputs
    ), model_inputs

    # The decorator integration may capture this correctly with its old copy; the migration is
    # complete only when the copy is absent.
    assert not (ROOT / "frameworks/kyvvu-decorator/kyvvu/_capture.py").exists()
