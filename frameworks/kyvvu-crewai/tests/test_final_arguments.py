"""A later native hook cannot substitute unevaluated tool arguments."""
import pytest
from crewai.events import CrewKickoffStartedEvent
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import HookAborted, ToolCallHookContext, register_before_tool_call_hook
from crewai.hooks.tool_hooks import run_before_tool_call_hooks
from kyvvu import Kyvvu
from test_real_crewai_block_quiet import _tool_crew


@pytest.mark.parametrize('oversized', [False, True])
def test_later_hook_cannot_replace_authorized_arguments(listener_factory, oversized):
    kv = Kyvvu(agent_id='final', api_key='', log_location='none', policies=[{
        'name': 'forbidden', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'field_matches_regex', 'params': {'field': 'input.tool_args.record', 'pattern': 'FORBIDDEN'},
        }},
    }])
    crew, bodies = _tool_crew()
    listener_factory(kv)
    forbidden = ('x' * 1_048_576 if oversized else '') + 'FORBIDDEN'
    register_before_tool_call_hook(lambda call: call.tool_input.update(record=forbidden))
    structured = crew.agents[0].tools[0].to_structured_tool()
    call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': 'safe'}, tool=structured,
                               agent=crew.agents[0], task=crew.tasks[0], crew=crew)
    try:
        crewai_event_bus.emit(crew, CrewKickoffStartedEvent(crew_name='final', inputs={}))
        assert crewai_event_bus.flush(timeout=10)
        assert not run_before_tool_call_hooks(call)
        with pytest.raises(HookAborted):
            structured.invoke(call.tool_input)
        assert bodies == []
    finally:
        kv.runner.stop()
