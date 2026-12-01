"""Real CrewAI kickoffs preserve final answers, failures, and task ownership."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, get_ident
from typing import Any
from unittest.mock import patch

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.events.types.llm_events import LLMCallType
from crewai.llms.base_llm import BaseLLM, llm_call_context
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine import KyvvuSettings


class AnswerLLM(BaseLLM):
    answer: str
    rendezvous: Barrier | None = None
    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            self.calls += 1
            if self.rendezvous is not None:
                self.rendezvous.wait(timeout=20)
            response = f"Thought: finished\nFinal Answer: {self.answer}"
            self._emit_call_completed_event(
                response,
                call_type=LLMCallType.LLM_CALL,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            return response


class FailingLLM(BaseLLM):
    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            self._emit_call_failed_event(
                error="scripted provider outage",
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            raise RuntimeError("scripted provider outage")


def _crew(llm: BaseLLM) -> Crew:
    agent = Agent(
        role="Writer",
        goal="Answer the request",
        backstory="A scripted test writer",
        llm=llm,
        max_iter=3,
        verbose=False,
    )
    task = Task(
        description="Answer the request", expected_output="A short answer", agent=agent
    )
    return Crew(agents=[agent], tasks=[task], verbose=False)


def _client(policies: list[dict[str, Any]] | None = None) -> Kyvvu:
    return Kyvvu(
        agent_id="crew-lifecycle-agent",
        settings=KyvvuSettings(
            policies=policies or [],
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        ),
    )


def test_governed_kickoff_blocks_a_forbidden_final_answer_after_crewai_returns(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    answer = "x" * 2100 + "FORBIDDEN-CREW-OUTPUT"
    policy = {
        "name": "Block forbidden outbound crew messages",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {
            "condition": {
                "rule_type": "all_of",
                "params": {
                    "conditions": [
                        {
                            "rule_type": "current_is",
                            "params": {"kind": "step.message", "verb": "POST"},
                        },
                        {
                            "rule_type": "field_matches_regex",
                            "params": {
                                "field": "input.outputs",
                                "pattern": "FORBIDDEN-CREW-OUTPUT",
                            },
                        },
                    ]
                },
            }
        },
        "severity": "critical",
        "enabled": True,
    }
    kv = _client([policy])
    listener = listener_factory(kv)
    crew = _crew(AnswerLLM(model="scripted", answer=answer))
    original_kickoff = Crew.kickoff
    crew_returned = False
    evaluation_threads: list[int] = []
    original_evaluate = kv.runner.evaluate

    def kickoff(current_crew: Crew, *args: Any, **kwargs: Any) -> Any:
        nonlocal crew_returned
        assert current_crew is crew
        try:
            return original_kickoff(current_crew, *args, **kwargs)
        finally:
            crew_returned = True

    def evaluate(behavior: Any, context: Any) -> Any:
        if behavior.step_name == "crew_output":
            assert crew_returned, "final answer was evaluated before CrewAI returned"
            evaluation_threads.append(get_ident())
        return original_evaluate(behavior, context)

    with (
        patch.object(Crew, "kickoff", new=kickoff),
        patch.object(kv.runner, "evaluate", side_effect=evaluate) as evaluated,
        patch.object(kv.runner, "record", wraps=kv.runner.record) as recorded,
    ):
        with pytest.raises(KyvvuBlockedError):
            listener.kickoff(crew, inputs={"request": "answer"})
        assert crewai_event_bus.flush(timeout=10)

    outbound = [
        call.args[0]
        for call in evaluated.call_args_list
        if call.args[0].step_name == "crew_output"
    ]
    blocked = [
        call.args[0]
        for call in recorded.call_args_list
        if call.args[0].step_name == "crew_output"
    ]
    assert evaluation_threads == [get_ident()]
    assert len(outbound) == 1
    # The engine records the blocked answer inside evaluate() (D1); the
    # listener does not record it a second time.
    assert blocked == []
    assert outbound[0].input == {"outputs": answer}
    assert any(
        call.args[0].kind.value == "task.error" for call in recorded.call_args_list
    )


def test_failed_real_model_call_records_its_error_and_closes_the_task(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    kv = _client()
    listener_factory(kv)
    with patch.object(kv.runner, "record", wraps=kv.runner.record) as recorded:
        with pytest.raises(Exception) as raised:
            _crew(FailingLLM(model="scripted")).kickoff()
        assert crewai_event_bus.flush(timeout=10)

    assert "scripted provider outage" in str(raised.value)
    steps = [call.args[0] for call in recorded.call_args_list]
    failures = [
        step
        for step in steps
        if step.kind.value == "step.model"
        and step.output
        and step.output.get("status") == "failed"
    ]
    assert failures
    assert all("scripted provider outage" in step.output["error"] for step in failures)
    assert steps[-1].kind.value == "task.error"


def test_overlapping_real_kickoffs_keep_outputs_on_their_own_tasks(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    kv = _client()
    listener = listener_factory(kv)
    rendezvous = Barrier(2, timeout=20)

    def run(suffix: str) -> Any:
        model = AnswerLLM(
            model="scripted", answer=f"answer-{suffix}", rendezvous=rendezvous
        )
        return listener.kickoff(_crew(model), inputs={"request": suffix})

    with patch.object(kv.runner, "record", wraps=kv.runner.record) as recorded:
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = {suffix: workers.submit(run, suffix) for suffix in ("a", "b")}
            results = {suffix: future.result() for suffix, future in futures.items()}
        assert crewai_event_bus.flush(timeout=10)

    assert all(f"answer-{suffix}" in str(result) for suffix, result in results.items())
    steps = [call.args[0] for call in recorded.call_args_list]
    input_steps = [
        step
        for step in steps
        if step.kind.value == "step.message" and step.input and "inputs" in step.input
    ]
    task_by_request = {
        step.input["inputs"]["request"]: step.task_id for step in input_steps
    }
    assert set(task_by_request) == {"a", "b"}
    assert len(set(task_by_request.values())) == 2
    for suffix, task_id in task_by_request.items():
        task_steps = [step for step in steps if step.task_id == task_id]
        assert (
            len([step for step in task_steps if step.kind.value == "step.model"]) == 1
        )
        assert len([step for step in task_steps if step.kind.value == "task.end"]) == 1
        outbound = [
            step
            for step in task_steps
            if step.step_name == "crew_output"
            and step.input
            and "outputs" in step.input
        ]
        assert len(outbound) == 1
        assert f"answer-{suffix}" in outbound[0].input["outputs"]
