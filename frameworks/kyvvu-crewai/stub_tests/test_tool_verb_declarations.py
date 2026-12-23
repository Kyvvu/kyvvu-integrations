"""CrewAI tool hooks honor explicit declarations after name sanitization."""
from __future__ import annotations

from crewai.events import (  # type: ignore[import-untyped]
    CrewKickoffStartedEvent, ToolUsageFinishedEvent, ToolUsageStartedEvent,
)
from crewai.hooks import HookAborted  # type: ignore[import-untyped]
import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_crewai import KyvvuCrewAIListener
from kyvvu_engine.schemas import Action, EvalResult
from kyvvu_templates import BehaviorTemplate
from unittest.mock import MagicMock


def _listener(**options: object) -> KyvvuCrewAIListener:
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="crew-tools",
        agent_id="agent-tools", **options,  # type: ignore[arg-type]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return KyvvuCrewAIListener(kv)


def _tool_verb(event_bus: object, listener: KyvvuCrewAIListener, name: str) -> str:
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))  # type: ignore[attr-defined]
    listener.kv.runner.reset_mock()
    listener.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    event_bus.emit(ToolUsageStartedEvent(tool_name=name, event_id="tool-1"))  # type: ignore[attr-defined]
    evaluated = listener.kv.runner.evaluate.call_args.args[0]
    event_bus.emit(ToolUsageFinishedEvent(  # type: ignore[attr-defined]
        tool_name=name, started_event_id="tool-1", output="done",
    ))
    recorded = [
        call.args[0] for call in listener.kv.runner.record.call_args_list
        if call.args[0].step_name == name
    ]
    assert len(recorded) == 1
    assert evaluated.kind.value == recorded[0].kind.value == "step.resource"
    assert evaluated.step_name == recorded[0].step_name == name
    assert evaluated.verb == recorded[0].verb
    assert recorded[0].verb is not None
    return recorded[0].verb.value


@pytest.mark.parametrize(("name", "verb"), [
    ("search_kb", "GET"), ("get_and_delete_user", "DELETE"), ("refund_customer", "POST"),
])
def test_undeclared_crew_tool_records_the_verb_of_its_name(event_bus: object, name: str, verb: str) -> None:
    assert _tool_verb(event_bus, _listener(), name) == verb


def test_crew_read_declaration_matches_sanitized_tool_name(event_bus: object) -> None:
    assert _tool_verb(
        event_bus, _listener(read_only_tools=["Search Web Tool"]),
        "search_web_tool",
    ) == "GET"


def test_crew_read_declaration_matches_camel_case_tool_name(event_bus: object) -> None:
    assert _tool_verb(
        event_bus, _listener(read_only_tools=["SearchWebTool"]),
        "search_web_tool",
    ) == "GET"


def test_crew_read_declaration_matches_hashed_long_tool_name(event_bus: object) -> None:
    assert _tool_verb(
        event_bus, _listener(read_only_tools=["SearchWebTool" * 7]),
        "search_web_tool_search_web_tool_search_web_tool_search_5965b20a",
    ) == "GET"


def test_crew_read_declaration_does_not_match_a_longer_name(event_bus: object) -> None:
    assert _tool_verb(
        event_bus, _listener(read_only_tools=["Query Web Tool"]),
        "query_web_tool_extra",
    ) == "POST"


def test_crew_write_declaration_overrides_read_name_template(event_bus: object) -> None:
    assert _tool_verb(
        event_bus, _listener(write_tools=["search_web"]), "search_web",
    ) == "POST"


def test_crew_write_declaration_overrides_custom_template_get(
    event_bus: object, tmp_path,
) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "read_tool.yaml"
    path.write_text("""
name: read-tool
version: "1"
rules:
  - id: start
    match: {event: crew_kickoff_started}
    behavior: {kind: task.start, step_name: crew}
  - id: end
    match: {event: crew_kickoff_completed}
    behavior: {kind: task.end, step_name: crew}
  - id: error
    match: {event: crew_kickoff_failed}
    behavior: {kind: task.error, step_name: crew}
  - id: input
    match: {event: on_message_in}
    behavior: {kind: step.message, verb: GET, step_name: input}
  - id: tool
    match: {event: tool_usage_started}
    behavior: {kind: step.resource, verb: GET, step_name: "{{ name }}"}
""")
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="crew-tools",
        agent_id="agent-tools", write_tools=["search_web"],  # type: ignore[call-arg]
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    listener = KyvvuCrewAIListener(kv, template=BehaviorTemplate.from_path(path))
    assert _tool_verb(event_bus, listener, "search_web") == "POST"


def test_crew_tool_with_untrusted_target_needs_a_verb_declaration(
    event_bus: object, tmp_path,
) -> None:  # type: ignore[no-untyped-def]
    path = tmp_path / "untrusted_tool.yaml"
    path.write_text("""
name: untrusted-tool
version: "1"
rules:
  - id: start
    match: {event: crew_kickoff_started}
    behavior: {kind: task.start, step_name: crew}
  - id: end
    match: {event: crew_kickoff_completed}
    behavior: {kind: task.end, step_name: crew}
  - id: error
    match: {event: crew_kickoff_failed}
    behavior: {kind: task.error, step_name: crew}
  - id: input
    match: {event: on_message_in}
    behavior: {kind: step.message, verb: GET, step_name: input}
  - id: tool
    match: {event: tool_usage_started}
    behavior:
      kind: step.resource
      verb: GET
      step_name: "{{ name }}"
      properties: {target: {trust: untrusted}}
""")
    kv = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="crew-tools",
        agent_id="agent-tools",
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    KyvvuCrewAIListener(kv, template=BehaviorTemplate.from_path(path))
    event_bus.emit(CrewKickoffStartedEvent(crew_name="crew"))  # type: ignore[attr-defined]
    with pytest.raises(HookAborted, match="search_web") as caught:
        event_bus.emit(ToolUsageStartedEvent(tool_name="search_web"))  # type: ignore[attr-defined]
    assert isinstance(caught.value.__cause__, KyvvuConfigError)
