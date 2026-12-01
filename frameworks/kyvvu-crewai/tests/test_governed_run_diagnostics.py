"""What a governed CrewAI run prints, with the bundled baseline loaded (#800).

A successful ``listener.kickoff()`` logged ``CrewAI event has no live kickoff``
once per tool and model call, because CrewAI parents those events on the
agent executor's internal ``FlowStartedEvent``, which the listener did not
follow. The baseline's Art. 50 warning on ``crew_output`` named a line in
``kyvvu_crewai/crewai.py`` rather than the caller's. A direct
``crew.kickoff()`` also evaluates and records the final answer, even though
its event bus cannot withhold a blocked answer from the caller.
"""

from __future__ import annotations

import logging
import warnings
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.events.types.llm_events import LLMCallType
from crewai.llms.base_llm import BaseLLM, llm_call_context
from crewai.tools import tool
from kyvvu import Kyvvu
from importlib.resources import files
from kyvvu_engine import load_manifest_policies


@dataclass
class _Sink:
    runs_inline: bool = True
    steps: list[dict[str, Any]] = field(default_factory=list)

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        self.steps.extend(deepcopy(steps))
        return True


class _ScriptedLLM(BaseLLM):
    responses: list[str]
    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages, from_task=kwargs.get("from_task"), from_agent=kwargs.get("from_agent"),
            )
            self.calls += 1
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


def _crew() -> Crew:
    llm = _ScriptedLLM(
        model="scripted",
        responses=[
            'Thought: search\nAction: search_web\nAction Input: {"query": "AI Act"}',
            "Thought: done\nFinal Answer: Article 50 covers transparency.",
        ],
    )
    agent = Agent(
        role="Researcher", goal="Answer", backstory="A scripted researcher",
        llm=llm, tools=[_search_web], max_iter=3, verbose=False,
    )
    task = Task(description="Research {topic}", expected_output="One sentence", agent=agent)
    return Crew(agents=[agent], tasks=[task], verbose=False)


def _kv(sink: _Sink) -> Kyvvu:
    kv = Kyvvu(
        agent_id="research-crew",
        declared_tools=["search_web"],
        policies=load_manifest_policies(str(files("kyvvu_crewai") / "manifests" / "example.yaml")),
        log_location="none",
    )
    kv.runner._exporters.append(sink)
    return kv


def test_governed_kickoff_logs_no_orphan_events_and_warns_at_the_caller(
    listener_factory: Callable[[Kyvvu], Any], caplog: pytest.LogCaptureFixture,
) -> None:
    sink = _Sink()
    listener = listener_factory(_kv(sink))

    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai"):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            result = listener.kickoff(_crew(), inputs={"topic": "AI governance"})
        assert crewai_event_bus.flush(timeout=10)

    assert "Article 50" in str(result)
    assert not [r for r in caplog.records if "no live kickoff" in r.getMessage()]
    [warning] = [w for w in caught if "Policy warning on 'crew_output'" in str(w.message)]
    assert warning.filename == __file__, warning.filename
    assert "risk_score=0.75" in str(warning.message)
    [message] = [s for s in sink.steps if s["step_name"] == "crew_output"]
    assert message["meta"]["kyvvu.eval"]["action"] == "warn"


def test_direct_kickoff_evaluates_and_records_the_final_answer(
    listener_factory: Callable[[Kyvvu], Any], caplog: pytest.LogCaptureFixture,
) -> None:
    sink = _Sink()
    listener_factory(_kv(sink))

    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai"):
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            _crew().kickoff(inputs={"topic": "AI governance"})
            # Inside catch_warnings: on a direct kickoff the final answer is
            # evaluated on the event bus's thread, which may not have run yet
            # when kickoff() returns. Flushing after the block let a slow bus
            # issue the policy warning once nothing was recording it.
            assert crewai_event_bus.flush(timeout=10)

    messages = [r.getMessage() for r in caplog.records]
    assert any("listener.kickoff(crew, inputs=...)" in m for m in messages), messages
    assert not [m for m in messages if "no live kickoff" in m]
    [warning] = [w for w in caught if "Policy warning on 'crew_output'" in str(w.message)]
    assert "risk_score=0.75" in str(warning.message)
    [message] = [s for s in sink.steps if s["step_name"] == "crew_output"]
    assert message["meta"]["kyvvu.eval"]["action"] == "warn"
    assert sink.steps[-1]["kind"] == "task.end"
