"""A governed CrewAI kickoff decides whether its final message may reach the caller."""
from __future__ import annotations

import json
import logging
from threading import get_ident
from typing import Any
from unittest.mock import patch

import pytest
from crewai.hooks import HookAborted
from crewai.events import CrewKickoffCompletedEvent, CrewKickoffStartedEvent  # type: ignore[import-untyped]

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine import KyvvuSettings


_OUTBOUND_MESSAGE_POLICY = {
    "name": "Block forbidden outbound crew messages",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {"condition": {
        "rule_type": "all_of",
        "params": {"conditions": [
            {"rule_type": "current_is", "params": {
                "kind": "step.message", "verb": "POST",
            }},
            {"rule_type": "field_matches_regex",
                "params": {"field": "input.outputs", "pattern": "FORBIDDEN-CREW-OUTPUT"},
            },
        ]},
    }},
    "severity": "critical",
    "enabled": True,
}

_RESOURCE_POLICY = {
    "name": "Block resource writes",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {"condition": {
        "rule_type": "current_is",
        "params": {"kind": "step.resource", "verb": "POST"},
    }},
    "severity": "critical",
    "enabled": True,
}


class _CrewOutput:
    def __init__(self, text: str) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


class _CrewWithSwallowedEventErrors:
    """Model CrewAI returning a result even if a completion callback raises."""

    def __init__(self, event_bus: Any, output: _CrewOutput) -> None:
        self.event_bus = event_bus
        self.output = output
        self.kickoff_calls = 0
        self.kickoff_in_progress = False

    def kickoff(self, *, inputs: dict[str, str] | None = None) -> _CrewOutput:
        self.kickoff_calls += 1
        self.kickoff_in_progress = True
        try:
            self.event_bus.emit(CrewKickoffStartedEvent(crew_name="research", inputs=inputs))
            try:
                self.event_bus.emit(CrewKickoffCompletedEvent(crew_name="research", output=self.output))
            except KyvvuBlockedError:
                pass  # CrewAI's event bus does not pass callback blocks to kickoff callers.
        finally:
            self.kickoff_in_progress = False
        return self.output


def _listener(*, message_policy_loaded: bool = True, log_location: str = "none") -> KyvvuCrewAIListener:
    kv = Kyvvu(
        agent_id="crew-agent",
        settings=KyvvuSettings(
            policies=[_OUTBOUND_MESSAGE_POLICY if message_policy_loaded else _RESOURCE_POLICY],
            log_location=log_location,
            log_format="json",
            incident_location="none",
            sweep_enabled=False,
        ),
    )
    return KyvvuCrewAIListener(kv)


def _outbound_calls(calls: Any) -> list[Any]:
    return [
        call.args[0] for call in calls
        if call.args[0].kind.value == "step.message"
        and call.args[0].verb.value == "POST"
    ]


@pytest.mark.parametrize(
    "response",
    ["FORBIDDEN-CREW-OUTPUT", "x" * 2100 + "FORBIDDEN-CREW-OUTPUT"],
    ids=["short-response", "forbidden-text-beyond-event-preview"],
)
def test_governed_kickoff_raises_for_blocked_final_message_and_records_one_block(
    event_bus: Any, response: str,
) -> None:
    listener = _listener()
    crew = _CrewWithSwallowedEventErrors(event_bus, _CrewOutput(response))
    runner = listener.kv.runner
    evaluation_threads: list[int] = []
    original_evaluate = runner.evaluate

    def evaluate(behavior: Any, context: Any) -> Any:
        if behavior.step_name == "crew_output":
            assert not crew.kickoff_in_progress, "outbound evaluation ran before crew.kickoff returned"
            evaluation_threads.append(get_ident())
        return original_evaluate(behavior, context)

    with (
        patch.object(runner, "evaluate", side_effect=evaluate) as evaluated,
        patch.object(runner, "record", wraps=runner.record) as recorded,
    ):
        with pytest.raises(HookAborted) as raised:
            listener.kickoff(crew, inputs={"query": "research"})

    assert crew.kickoff_calls == 1
    assert evaluation_threads == [get_ident()]
    outbound = _outbound_calls(evaluated.call_args_list)
    assert len(outbound) == 1
    assert outbound[0].step_name == "crew_output"
    assert outbound[0].input == {"outputs": response}
    assert outbound[0].output is None
    # The engine recorded the blocked answer inside evaluate() (D1), once; the
    # listener does not record it a second time.
    assert _outbound_calls(recorded.call_args_list) == []
    assert raised.value.__cause__.result.recorded_seq is not None
    assert any(call.args[0].kind.value == "task.error" for call in recorded.call_args_list)


def test_governed_kickoff_returns_allowed_output_unchanged(event_bus: Any) -> None:
    listener = _listener()
    output = _CrewOutput("A public answer")
    crew = _CrewWithSwallowedEventErrors(event_bus, output)
    runner = listener.kv.runner
    evaluation_after_kickoff: list[bool] = []
    original_evaluate = runner.evaluate

    def evaluate(behavior: Any, context: Any) -> Any:
        if behavior.step_name == "crew_output":
            evaluation_after_kickoff.append(not crew.kickoff_in_progress)
        return original_evaluate(behavior, context)

    with (
        patch.object(runner, "evaluate", side_effect=evaluate) as evaluated,
        patch.object(runner, "record", wraps=runner.record) as recorded,
    ):
        result = listener.kickoff(crew, inputs={"query": "research"})

    assert crew.kickoff_calls == 1
    assert evaluation_after_kickoff == [True]
    assert result is output
    outbound = _outbound_calls(evaluated.call_args_list)
    assert len(outbound) == 1
    assert outbound[0].input == {"outputs": "A public answer"}
    assert outbound[0].output is None
    completed = _outbound_calls(recorded.call_args_list)
    assert len(completed) == 1
    assert completed[0].output["status"] == "success"
    assert any(call.args[0].kind.value == "task.end" for call in recorded.call_args_list)


def test_direct_kickoff_reports_a_blocked_final_message_in_its_trace(
    event_bus: Any, capsys: pytest.CaptureFixture[str], caplog: pytest.LogCaptureFixture,
) -> None:
    listener = _listener(log_location="stdout")
    output = _CrewOutput("FORBIDDEN-CREW-OUTPUT")
    crew = _CrewWithSwallowedEventErrors(event_bus, output)

    with caplog.at_level(logging.WARNING, logger="kyvvu_crewai.crewai"):
        result = crew.kickoff(inputs={"query": "research"})

    assert result is output  # CrewAI may still deliver a blocked answer.
    assert listener.is_blocked
    blocked = listener.blocked_exception
    assert isinstance(blocked, KyvvuBlockedError)
    assert blocked.result.recorded_seq is not None
    assert any(
        "cannot stop" in record.getMessage() and "listener.kickoff" in record.getMessage()
        for record in caplog.records
    )

    trace = json.loads(capsys.readouterr().out)
    messages = [
        step for step in trace["steps"]
        if step["kind"] == "step.message" and step["verb"] == "POST"
    ]
    assert len(messages) == 1
    assert messages[0]["step_name"] == "crew_output"
    assert messages[0]["input"] == {"outputs": str(output)}
    assert messages[0]["output"]["status"] == "blocked"
    assert messages[0]["meta"]["kyvvu.eval"]["action"] == "block"
    assert trace["steps"][-1]["kind"] == "task.error"
    assert not any(step["kind"] == "task.end" for step in trace["steps"])


@pytest.mark.parametrize("message_policy_loaded", [True, False])
def test_direct_kickoff_evaluates_allowed_answer_once_and_warns_only_for_content_policy(
    event_bus: Any, caplog: pytest.LogCaptureFixture, message_policy_loaded: bool,
) -> None:
    listener = _listener(message_policy_loaded=message_policy_loaded)
    output = _CrewOutput("A public answer")
    crew = _CrewWithSwallowedEventErrors(event_bus, output)
    runner = listener.kv.runner

    with (
        caplog.at_level(logging.WARNING, logger="kyvvu_crewai.crewai"),
        patch.object(runner, "evaluate", wraps=runner.evaluate) as evaluated,
        patch.object(runner, "record", wraps=runner.record) as recorded,
    ):
        result = crew.kickoff(inputs={"query": "research"})

    assert result is output
    assert not listener.is_blocked
    warned = any(
        "listener.kickoff" in record.getMessage().lower()
        for record in caplog.records
        if record.levelno == logging.WARNING and record.name == "kyvvu_crewai.crewai"
    )
    assert warned is message_policy_loaded
    outbound_evaluations = _outbound_calls(evaluated.call_args_list)
    assert len(outbound_evaluations) == 1
    assert outbound_evaluations[0].input == {"outputs": str(output)}
    outbound_records = _outbound_calls(recorded.call_args_list)
    assert len(outbound_records) == 1
    assert outbound_records[0].input == {"outputs": str(output)}
    assert outbound_records[0].output["status"] == "success"
