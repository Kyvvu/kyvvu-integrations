"""``listener.gate()`` records a gate inside a real CrewAI run (#809).

Every baseline-governed crew warned on ``crew_output`` (EU AI Act Art. 50):
the answer was delivered with no passing gate after the model call, and code
CrewAI runs during a kickoff -- a task guardrail -- had no way to record one,
because it runs with no Kyvvu task selected. ``listener.gate()`` resolves the
running kickoff the way the call hooks do and writes the gate into its task.
"""

import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from threading import Barrier
from typing import Any

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.events.types.llm_events import LLMCallType
from crewai.llms.base_llm import BaseLLM, llm_call_context
from crewai.tasks.task_output import TaskOutput
from crewai.tools import tool
from kyvvu import Kyvvu, KyvvuConfigError
from importlib.resources import files
from kyvvu_engine import load_manifest_policies
from kyvvu_templates import BehaviorTemplate

from conformance.aag import check_batches

MARKING = "AI-generated content must be marked before delivery"
DISCLOSURE = "Chatbot disclosure gate required before outbound messages"


@dataclass
class _Sink:
    runs_inline: bool = True
    batches: list[dict[str, Any]] = field(default_factory=list)

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.batches.append({"agent_id": agent_id, "task_id": task_id, "steps": deepcopy(steps)})
        return True

    @property
    def steps(self) -> list[dict[str, Any]]:
        """Every exported step, labelled with the task its batch belongs to."""
        return [
            {**step, "task_id": batch["task_id"]}
            for batch in self.batches for step in batch["steps"]
        ]


class _ScriptedLLM(BaseLLM):
    responses: list[str]
    rendezvous: Barrier | None = None
    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages, from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            self.calls += 1
            if self.rendezvous is not None:
                self.rendezvous.wait(timeout=20)
            response = self.responses[min(self.calls - 1, len(self.responses) - 1)]
            self._emit_call_completed_event(
                response, call_type=LLMCallType.LLM_CALL,
                from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            return response


@tool("search_web")
def _search_web(query: str) -> str:
    """Search the web."""
    return "Article 50 covers transparency."


def _crew(guardrail: Callable[[TaskOutput], tuple[bool, Any]], *, answer: str = "Article 50 covers transparency.",
          rendezvous: Barrier | None = None, tools: list[Any] | None = None,
          callback: Callable[[TaskOutput], None] | None = None) -> Crew:
    llm = _ScriptedLLM(
        model="scripted",
        rendezvous=rendezvous,
        responses=[
            'Thought: search\nAction: search_web\nAction Input: {"query": "AI Act"}',
            f"Thought: done\nFinal Answer: {answer}",
        ],
    )
    agent = Agent(
        role="Researcher", goal="Answer", backstory="A scripted researcher",
        llm=llm, tools=tools or [_search_web], max_iter=3, verbose=False,
    )
    task = Task(
        description="Research {topic}", expected_output="One sentence", agent=agent,
        guardrail=guardrail, callback=callback,
    )
    return Crew(agents=[agent], tasks=[task], verbose=False)


def _kv(sink: _Sink) -> Kyvvu:
    kv = Kyvvu(
        agent_id="research-crew",
        declared_tools=["search_web"],
        read_only_tools=["search_web"],
        policies=load_manifest_policies(str(files("kyvvu_crewai") / "manifests" / "example.yaml")),
        log_location="none",
    )
    kv.runner._exporters.append(sink)
    return kv


def _violated(step: dict[str, Any]) -> set[str]:
    return {p["name"] for p in step["meta"]["kyvvu.eval"]["policies"] if p["violated"]}


@pytest.mark.parametrize("replacement", [False, True], ids=["shipped", "origin-main-v1"])
def test_a_passing_guardrail_gate_clears_both_article_50_policies(
    listener_factory: Callable[..., Any], replacement: bool,
) -> None:
    sink = _Sink()
    if replacement:
        # Exact origin/main template at 0a1c073d6d962958ee5ba74cdfca97bcb73baaf4.
        legacy = BehaviorTemplate.from_path(Path(__file__).parent / "fixtures/origin-main.template.yaml")
        base = BehaviorTemplate.from_path(str(files("kyvvu_crewai") / "templates/crewai.template.yaml"))
        listener = listener_factory(_kv(sink), template=base.overlay(legacy))
    else:
        listener = listener_factory(_kv(sink))

    def disclose(output: TaskOutput) -> tuple[bool, Any]:
        listener.gate("ai_disclosure", kind="guardrail", decision="pass", marked=True)
        return True, output

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        result = listener.kickoff(_crew(disclose), inputs={"topic": "AI governance"})
    assert crewai_event_bus.flush(timeout=10)

    assert "Article 50" in str(result)
    assert not [w for w in caught if "Policy warning" in str(w.message)]
    steps = sink.steps
    names = [step["step_name"] for step in steps]
    [gate] = [step for step in steps if step["kind"] == "step.gate"]
    last_model = max(i for i, step in enumerate(steps) if step["kind"] == "step.model")
    # After the last model call and before the answer is delivered.
    assert last_model < steps.index(gate) < names.index("crew_output")
    assert gate["step_name"] == "ai_disclosure"
    assert gate["output"]["decision"] == "pass"
    assert gate["properties"]["kind"] == "guardrail"
    assert gate["properties"]["marked"] is True
    assert gate["properties"]["crewai"]["task_description"] == "Research AI governance"
    [message] = [step for step in steps if step["step_name"] == "crew_output"]
    assert message["meta"]["kyvvu.eval"]["action"] == "allow"
    assert {MARKING, DISCLOSURE} <= {p["name"] for p in message["meta"]["kyvvu.eval"]["policies"]}
    assert _violated(message) == set()
    assert {step["task_id"] for step in steps} == {gate["task_id"]}
    check_batches(sink.batches)


def test_a_denied_gate_is_recorded_but_does_not_clear_the_disclosure_policy(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    sink = _Sink()
    listener = listener_factory(_kv(sink))

    def refuse(output: TaskOutput) -> tuple[bool, Any]:
        listener.gate("ai_disclosure", kind="human", decision="deny")
        return True, output

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        # Recording a decision is not a block: the run completes.
        result = listener.kickoff(_crew(refuse), inputs={"topic": "AI governance"})
    assert crewai_event_bus.flush(timeout=10)

    assert "Article 50" in str(result)
    [gate] = [step for step in sink.steps if step["kind"] == "step.gate"]
    assert gate["output"]["decision"] == "deny"
    assert gate["properties"]["kind"] == "human"
    [message] = [step for step in sink.steps if step["step_name"] == "crew_output"]
    assert message["meta"]["kyvvu.eval"]["action"] == "warn"
    assert DISCLOSURE in _violated(message)
    assert [w for w in caught if "Policy warning on 'crew_output'" in str(w.message)]
    assert sink.steps[-1]["kind"] == "task.end"


def test_a_gate_from_a_direct_crew_kickoff_lands_in_its_task(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    """No run scope: the gate resolves through CrewAI's event ancestry alone."""
    sink = _Sink()
    listener = listener_factory(_kv(sink))

    def disclose(output: TaskOutput) -> tuple[bool, Any]:
        listener.gate("ai_disclosure", kind="guardrail", decision="pass")
        return True, output

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        _crew(disclose).kickoff(inputs={"topic": "AI governance"})
    assert crewai_event_bus.flush(timeout=10)

    steps = sink.steps
    [gate] = [step for step in steps if step["kind"] == "step.gate"]
    assert {step["task_id"] for step in steps} == {gate["task_id"]}
    assert [step["kind"] for step in steps][-1] == "task.end"


def test_gate_outside_a_kickoff_raises_a_config_error(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    listener = listener_factory(_kv(_Sink()))
    with pytest.raises(KyvvuConfigError, match="outside a governed CrewAI kickoff"):
        listener.gate("ai_disclosure", decision="pass")


@pytest.mark.parametrize(
    ("kind", "decision", "message"),
    [
        ("guardrail", "maybe", "decision must be pass or deny"),
        ("robot", "pass", "properties.kind must be human or guardrail"),
    ],
)
def test_gate_refuses_a_shape_the_engine_would_not_read(
    listener_factory: Callable[[Kyvvu], Any], kind: str, decision: str, message: str,
) -> None:
    sink = _Sink()
    listener = listener_factory(_kv(sink))
    refused: list[Exception] = []

    def bad_gate(output: TaskOutput) -> tuple[bool, Any]:
        try:
            listener.gate("ai_disclosure", kind=kind, decision=decision)
        except ValueError as exc:
            refused.append(exc)
        return True, output

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        listener.kickoff(_crew(bad_gate), inputs={"topic": "AI governance"})
    assert crewai_event_bus.flush(timeout=10)

    [error] = refused
    assert message in str(error)
    assert not [step for step in sink.steps if step["kind"] == "step.gate"]


def test_concurrent_kickoffs_record_each_gate_in_its_own_task(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    sink = _Sink()
    listener = listener_factory(_kv(sink))
    # Both crews are inside their model call at the same moment.
    rendezvous = Barrier(2, timeout=20)

    def disclose(output: TaskOutput) -> tuple[bool, Any]:
        listener.gate("ai_disclosure", kind="guardrail", decision="pass", answer=output.raw)
        return True, output

    def run(suffix: str) -> Any:
        crew = _crew(disclose, answer=f"answer-{suffix}", rendezvous=rendezvous)
        return listener.kickoff(crew, inputs={"topic": suffix})

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        with ThreadPoolExecutor(max_workers=2) as workers:
            futures = {suffix: workers.submit(run, suffix) for suffix in ("a", "b")}
            results = {suffix: future.result() for suffix, future in futures.items()}
    assert crewai_event_bus.flush(timeout=10)

    assert all(f"answer-{suffix}" in str(result) for suffix, result in results.items())
    assert not [w for w in caught if "Policy warning" in str(w.message)]
    steps = sink.steps
    gates = [step for step in steps if step["kind"] == "step.gate"]
    outputs = [step for step in steps if step["step_name"] == "crew_output"]
    assert len(gates) == 2 and len(outputs) == 2
    assert len({gate["task_id"] for gate in gates}) == 2
    for gate in gates:
        [delivered] = [step for step in outputs if step["task_id"] == gate["task_id"]]
        assert delivered["input"]["outputs"] == gate["properties"]["answer"]
        assert _violated(delivered) == set()
    check_batches(sink.batches)


def test_a_gate_from_a_tool_and_a_task_callback_lands_in_the_running_task(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    """The guardrail is not special: any code CrewAI runs in the kickoff can record."""
    sink = _Sink()
    listener = listener_factory(_kv(sink))

    @tool("search_web")
    def search_web(query: str) -> str:
        """Search the web."""
        listener.gate("source_check", kind="guardrail", decision="pass")
        return "Article 50 covers transparency."

    def on_task_done(output: TaskOutput) -> None:
        listener.gate("task_review", kind="human", decision="pass")

    crew = _crew(lambda output: (True, output), tools=[search_web], callback=on_task_done)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        listener.kickoff(crew, inputs={"topic": "AI governance"})
    assert crewai_event_bus.flush(timeout=10)

    steps = sink.steps
    gates = [step["step_name"] for step in steps if step["kind"] == "step.gate"]
    assert gates == ["source_check", "task_review"]
    assert len({step["task_id"] for step in steps}) == 1
    names = [step["step_name"] for step in steps]
    assert names.index("task_review") < names.index("crew_output")
    check_batches(sink.batches)
