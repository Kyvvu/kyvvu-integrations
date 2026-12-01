"""A real CrewAI crew is governed and exported through the separate adapter."""

from __future__ import annotations

from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from importlib import resources
from typing import Any
from unittest.mock import patch

import pytest
from crewai import Agent, Crew, Task
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted
from crewai.events.types.llm_events import LLMCallType
from crewai.llms.base_llm import BaseLLM, llm_call_context
from crewai.tools import tool
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine import KyvvuSettings

from conformance.aag import check_batches


@dataclass
class BatchSink:
    runs_inline: bool = True
    batches: list[dict[str, Any]] = field(default_factory=list)

    def export_task(
        self, agent_id: str, task_id: str, steps: list[dict[str, Any]]
    ) -> bool:
        self.batches.append(
            {"agent_id": agent_id, "task_id": task_id, "steps": deepcopy(steps)}
        )
        return True


class ScriptedLLM(BaseLLM):
    responses: list[str]
    calls: int = 0

    def call(self, messages: Any, **kwargs: Any) -> str:
        with llm_call_context():
            self._emit_call_started_event(
                messages,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            self.calls += 1
            response = self.responses[min(self.calls - 1, len(self.responses) - 1)]
            self._emit_call_completed_event(
                response,
                call_type=LLMCallType.LLM_CALL,
                from_task=kwargs.get("from_task"),
                from_agent=kwargs.get("from_agent"),
            )
            return response


def _crew(llm: ScriptedLLM, tools: list[Any] | None = None) -> Crew:
    agent = Agent(
        role="Operator",
        goal="Answer the request",
        backstory="A scripted test operator",
        llm=llm,
        tools=tools or [],
        max_iter=3,
        verbose=False,
    )
    task = Task(
        description="Answer the request", expected_output="A short answer", agent=agent
    )
    return Crew(agents=[agent], tasks=[task], verbose=False)


def test_default_template_is_packaged_with_the_crewai_distribution(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    kv = Kyvvu(
        agent_id="crew-template-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    listener = listener_factory(kv)
    assert listener.template_package.startswith("kyvvu_crewai")
    template = (
        resources.files(listener.template_package)
        / f"{listener.template_name}.template.yaml"
    )
    assert template.is_file()
    assert template.read_text(encoding="utf-8")


def test_real_crewai_tool_and_model_calls_export_an_aag_conforming_task(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    looked_up: list[str] = []

    @tool("lookup_record")
    def lookup_record(query: str) -> str:
        """Look up a record by query."""
        looked_up.append(query)
        return "record found"

    llm = ScriptedLLM(
        model="scripted",
        responses=[
            "Thought: look it up\n"
            "Action: lookup_record\n"
            'Action Input: {"query": "account"}',
            "Thought: finished\nFinal Answer: account found",
        ],
    )
    kv = Kyvvu(
        agent_id="crew-trace-agent",
        settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
    )
    sink = BatchSink()
    kv.runner._exporters.append(sink)
    listener = listener_factory(kv)

    result = listener.kickoff(_crew(llm, [lookup_record]), inputs={"query": "account"})
    assert crewai_event_bus.flush(timeout=10)

    assert "account found" in str(result)
    assert looked_up == ["account"]
    assert llm.calls == 2
    steps = [step for batch in sink.batches for step in batch["steps"]]
    assert {"task.start", "step.model", "step.resource", "task.end"} <= {
        step["kind"] for step in steps
    }
    assert any(step["step_name"] == "lookup_record" for step in steps)
    check_batches(sink.batches)


def test_real_crewai_blocks_a_tool_before_its_body_executes(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    executed: list[str] = []

    @tool("delete_record")
    def delete_record(record: str) -> str:
        """Delete a record."""
        executed.append(record)
        return "deleted"

    llm = ScriptedLLM(
        model="scripted",
        responses=[
            "Thought: delete it\n"
            "Action: delete_record\n"
            'Action Input: {"record": "important"}',
            "Thought: finished\nFinal Answer: deleted",
        ],
    )
    policy = {
        "name": "Block resource writes",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {
            "condition": {
                "rule_type": "current_is",
                "params": {"kind": "step.resource", "verb": "POST"},
            }
        },
        "severity": "critical",
        "enabled": True,
    }
    kv = Kyvvu(
        agent_id="crew-enforcement-agent",
        settings=KyvvuSettings(
            policies=[policy],
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        ),
    )
    listener_factory(kv)
    with patch.object(kv.runner, "record", wraps=kv.runner.record) as recorded:
        with pytest.raises(HookAborted) as raised:
            _crew(llm, [delete_record]).kickoff()
        assert crewai_event_bus.flush(timeout=10)

    assert executed == []
    assert llm.calls == 1
    assert any(
        isinstance(error, KyvvuBlockedError)
        for error in (
            raised.value,
            raised.value.__cause__,
            raised.value.__context__,
        )
    ) or "delete_record" in str(raised.value)
    steps = [call.args[0] for call in recorded.call_args_list]
    # The engine records the blocked tool call inside evaluate() (D1); the
    # listener must not record it a second time.
    assert (
        len(
            [
                step
                for step in steps
                if step.step_name == "delete_record"
                and step.output
                and step.output.get("status") == "blocked"
            ]
        )
        == 0
    )
    assert steps[-1].kind.value == "task.error"


def test_listener_kickoff_raises_kyvvu_blocked_error_for_a_blocked_tool(
    listener_factory: Callable[[Kyvvu], Any],
) -> None:
    """The documented ``except KyvvuBlockedError`` catches a tool block (#789).

    Without the translation in ``kickoff()``, CrewAI's ``HookAborted`` escaped
    instead, and the caller got a traceback.
    """
    executed: list[str] = []

    @tool("delete_record")
    def delete_record(record: str) -> str:
        """Delete a record."""
        executed.append(record)
        return "deleted"

    llm = ScriptedLLM(
        model="scripted",
        responses=[
            "Thought: delete it\n"
            "Action: delete_record\n"
            'Action Input: {"record": "important"}',
            "Thought: finished\nFinal Answer: deleted",
        ],
    )
    policy = {
        "name": "Block resource writes",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "params": {
            "condition": {
                "rule_type": "current_is",
                "params": {"kind": "step.resource", "verb": "POST"},
            }
        },
        "severity": "critical",
        "enabled": True,
    }
    kv = Kyvvu(
        agent_id="crew-kickoff-block-agent",
        settings=KyvvuSettings(
            policies=[policy],
            log_location="none",
            incident_location="none",
            sweep_enabled=False,
        ),
    )
    listener = listener_factory(kv)
    with pytest.raises(KyvvuBlockedError) as raised:
        listener.kickoff(_crew(llm, [delete_record]), inputs={"record": "important"})
    assert crewai_event_bus.flush(timeout=10)

    assert executed == []
    assert "Block resource writes" in str(raised.value)
