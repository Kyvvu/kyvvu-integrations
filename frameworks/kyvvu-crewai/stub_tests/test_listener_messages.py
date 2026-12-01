"""Test step.message framing: user input GET and crew output POST."""
from __future__ import annotations

from unittest.mock import patch

import pytest

from crewai.events import (  # type: ignore[import-untyped]  # stub
    CrewKickoffCompletedEvent,
    CrewKickoffStartedEvent,
)

from kyvvu_engine.schemas import Action, EvalResult
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine import KyvvuSettings


def _evaluate_step_types(listener: object) -> list[str]:
    """Extract kind values from all runner.evaluate calls."""
    from unittest.mock import MagicMock
    runner: MagicMock = listener.kv.runner  # type: ignore[union-attr]
    return [
        call[0][0].kind.value
        for call in runner.evaluate.call_args_list
    ]


def _evaluate_behaviors(listener: object) -> list[object]:
    """Extract all Behavior objects from runner.evaluate calls."""
    from unittest.mock import MagicMock
    runner: MagicMock = listener.kv.runner  # type: ignore[union-attr]
    return [call[0][0] for call in runner.evaluate.call_args_list]


def test_kickoff_emits_user_input_message(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffStartedEvent emits step.message GET for user input."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew", inputs={"query": "test"}))

    types = _evaluate_step_types(listener)
    assert "task.start" in types
    assert "step.message" in types

    behaviors = _evaluate_behaviors(listener)
    msg_behaviors = [b for b in behaviors if b.kind.value == "step.message"]
    assert len(msg_behaviors) == 1
    assert msg_behaviors[0].verb is not None
    assert msg_behaviors[0].verb.value == "GET"
    assert msg_behaviors[0].step_name == "user_input"


def test_completion_emits_crew_output_message(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """CrewKickoffCompletedEvent emits step.message POST before task.end."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew", output="final answer"))

    types = _evaluate_step_types(listener)
    assert "step.message" in types

    behaviors = _evaluate_behaviors(listener)
    msg_behaviors = [b for b in behaviors if b.kind.value == "step.message"]
    assert len(msg_behaviors) == 1
    assert msg_behaviors[0].verb is not None
    assert msg_behaviors[0].verb.value == "POST"
    assert msg_behaviors[0].step_name == "crew_output"
    assert msg_behaviors[0].input == {"outputs": "final answer"}
    assert msg_behaviors[0].output is None

    # Verify output message was recorded with the result
    recorded = [
        call[0][0]
        for call in listener.kv.runner.record.call_args_list
        if call[0][0].kind.value == "step.message"
    ]
    assert len(recorded) == 1
    assert recorded[0].input == msg_behaviors[0].input
    assert "final answer" in recorded[0].output["result"]


def test_completion_without_output_still_emits_message(listener, event_bus) -> None:  # type: ignore[no-untyped-def]
    """Completion with no output still emits step.message POST."""
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))

    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    event_bus.emit(CrewKickoffCompletedEvent(crew_name="crew"))

    types = _evaluate_step_types(listener)
    assert "step.message" in types

    behaviors = _evaluate_behaviors(listener)
    msg_behaviors = [b for b in behaviors if b.kind.value == "step.message"]
    assert len(msg_behaviors) == 1
    assert msg_behaviors[0].verb is not None
    assert msg_behaviors[0].verb.value == "POST"
    assert msg_behaviors[0].input == {}


def test_final_response_content_policy_blocks_and_closes_task(event_bus) -> None:  # type: ignore[no-untyped-def]
    """The final response must be evaluated before it can leave the crew."""
    policy = {
        "name": "Block forbidden crew output",
        "enforcement_point": "step_execution",
        "rule_type": "not",
        "severity": "critical",
        "params": {"condition": {
            "rule_type": "field_matches_regex",
            "params": {"field": "input.outputs", "pattern": "alice-secret-response"},
        }},
    }
    kv = Kyvvu(
        agent_id="crew-agent",
        settings=KyvvuSettings(
            policies=[policy], log_location="none", incident_location="none",
            sweep_enabled=False,
        ),
    )
    listener = KyvvuCrewAIListener(kv)
    runner = kv.runner
    with (
        patch.object(runner, "evaluate", wraps=runner.evaluate) as evaluate,
        patch.object(runner, "record", wraps=runner.record) as record,
        listener.run_scope() as scope,
    ):
        event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
        task_id = listener._crew_task_id
        with pytest.raises(KyvvuBlockedError):
            event_bus.emit(CrewKickoffCompletedEvent(
                crew_name="crew", output="alice-secret-response",
            ))

        assert listener.is_blocked
        assert scope.blocked_exception is listener.blocked_exception
        assert scope.finished.is_set()
        assert task_id not in kv._active_tasks

        evaluated = [
            call.args[0] for call in evaluate.call_args_list
            if call.args[0].step_name == "crew_output"
        ]
        assert len(evaluated) == 1
        assert evaluated[0].input == {"outputs": "alice-secret-response"}
        assert evaluated[0].output is None

        recorded = [call.args[0] for call in record.call_args_list]
        # The engine recorded the blocked answer inside evaluate() (D1); the
        # listener does not record it a second time.
        assert [b for b in recorded if b.step_name == "crew_output"] == []
        assert listener.blocked_exception.result.recorded_seq is not None
        assert any(b.kind.value == "task.error" for b in recorded)
        assert not any(b.kind.value == "task.end" for b in recorded)
