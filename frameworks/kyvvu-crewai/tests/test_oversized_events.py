"""D: native hooks deny oversized policy inputs before structured tool dispatch."""
from unittest.mock import patch


from crewai.events import CrewKickoffStartedEvent
from crewai.events.event_bus import crewai_event_bus
from crewai.hooks import ToolCallHookContext
from crewai.hooks.tool_hooks import run_before_tool_call_hooks, run_after_tool_call_hooks
from kyvvu import Kyvvu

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
            call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': 'small'},
                                      tool=structured, agent=crew.agents[0], task=crew.tasks[0], crew=crew)
            assert not run_before_tool_call_hooks(call)
            call.tool_result = structured.invoke(call.tool_input)
            run_after_tool_call_hooks(call)
            call = ToolCallHookContext(tool_name='delete_record', tool_input={'record': 'x' * 1_048_576},
                                      tool=structured, agent=crew.agents[0], task=crew.tasks[0], crew=crew)
            assert run_before_tool_call_hooks(call)
        actions = [c.args[0] for c in recorded.call_args_list if c.args[0].kind.value == 'step.resource']
        assert actions[0].output['status'] == 'success'
        assert actions[-1].output['status'] == 'blocked'
        assert actions[-1].properties['template_truncation']
        assert bodies == ['small']
    finally:
        kv.runner.stop()
