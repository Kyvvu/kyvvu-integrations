"""CrewAI event model calls carry no HTTP verb."""

from crewai.events import (  # type: ignore[import-untyped]
    CrewKickoffStartedEvent,
    LLMCallCompletedEvent,
    LLMCallStartedEvent,
)


def test_crewai_model_call_emits_no_verb(listener, event_bus) -> None:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))
    listener.kv.runner.reset_mock()

    event_bus.emit(LLMCallStartedEvent(call_id="call-1", model="gpt-4o"))
    event_bus.emit(LLMCallCompletedEvent(call_id="call-1", response="reply"))

    intended = listener.kv.runner.evaluate.call_args.args[0]
    completed = listener.kv.runner.record.call_args.args[0]
    assert intended.kind.value == "step.model"
    assert intended.verb is None
    assert completed.verb is None
