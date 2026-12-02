"""D: oversized tool inputs preserve native meaning and bound only trace copies."""
from unittest.mock import patch

from kyvvu import Kyvvu
from kyvvu_templates import limits
from langchain_core.tools import tool
from langgraph.graph import StateGraph, START, END
from kyvvu_langgraph import KyvvuLangGraphHandler


def test_oversized_event_keeps_kind():
    kv = Kyvvu(agent_id='oversized', api_key='', policies=[], log_location='none',
               read_only_tools=['local_tool'])
    handler = KyvvuLangGraphHandler(kv)
    bodies = []

    @tool
    def local_tool(value: str) -> str:
        """Return the unmodified input size."""
        bodies.append(value)
        return str(len(value))

    builder = StateGraph(dict)
    builder.add_node('tool', lambda state, config: {'result': local_tool.invoke(state, config=config)})
    builder.add_edge(START, 'tool')
    builder.add_edge('tool', END)
    governed = builder.compile()

    try:
        with patch.object(kv.runner, 'record', wraps=kv.runner.record) as recorded:
            for value in ('small', 'x' * 1_048_576):
                governed.invoke({'value': value}, config={
                    'callbacks': [handler], 'metadata': {'kyvvu': {'data': {'classification': 'secret'}}},
                })
        actions = [c.args[0] for c in recorded.call_args_list
                   if c.args[0].step_name == 'local_tool' and c.args[0].kind.value == 'step.resource'
                   and (c.args[0].output or {}).get('status') == 'success']
        assert len(actions) == 2
        small, large = actions
        assert large.kind == small.kind
        assert large.kind.value == 'step.resource'
        assert large.verb == small.verb
        assert large.properties['data'] == small.properties['data'] == {'classification': 'secret'}
        assert large.properties.get('target') == small.properties.get('target')
        assert large.properties['call_id']
        assert 'template_truncation' not in small.properties
        assert large.properties['template_truncation']
        assert limits.data_size(large.input) < 65_536
        assert bodies == ['small', 'x' * 1_048_576]
    finally:
        kv.runner.stop()
