"""D: native CrewAI hooks preserve meaning and bound the recorded payload."""
from unittest.mock import patch

from crewai.events import CrewKickoffStartedEvent
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import ToolCallHookContext
from crewai.hooks.tool_hooks import run_before_tool_call_hooks, run_after_tool_call_hooks
from kyvvu import Kyvvu
from kyvvu_templates import limits

from test_real_crewai_block_quiet import _tool_crew


def test_oversized_event_keeps_kind(listener_factory):
    kv = Kyvvu(agent_id='oversized', api_key='', log_location='none', policies=[])
    crew, bodies = _tool_crew()
    listener_factory(kv)
    structured = crew.agents[0].tools[0].to_structured_tool()
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='oversized', inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        with patch.object(kv.runner, 'record', wraps=kv.runner.record) as recorded:
            for value in ('small', 'x' * 1_048_576):
                call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': value},
                                          tool=structured, agent=crew.agents[0], task=crew.tasks[0], crew=crew)
                assert not run_before_tool_call_hooks(call)
                call.tool_result = structured.invoke(call.tool_input)
                run_after_tool_call_hooks(call)
        small, large = [c.args[0] for c in recorded.call_args_list
                        if c.args[0].kind.value == 'step.resource'
                        and (c.args[0].output or {}).get('status') == 'success']
        assert large.kind == small.kind
        assert large.verb == small.verb
        assert large.properties.get('data') == small.properties.get('data')
        assert large.properties.get('target') == small.properties.get('target')
        assert large.properties['call_id'] != small.properties['call_id']
        assert 'template_truncation' not in small.properties
        assert large.properties['template_truncation']
        assert limits.data_size(large.input) < 65_536
        assert bodies == ['small', 'x' * 1_048_576]
    finally:
        kv.runner.stop()
