"""D: oversized policy inputs are denied before native tool dispatch."""
from unittest.mock import patch

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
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
            governed.invoke({'value': 'small'}, config={
                'callbacks': [handler], 'metadata': {'kyvvu': {'data': {'classification': 'secret'}}},
            })
            with pytest.raises(KyvvuBlockedError, match='full input required'):
                governed.invoke({'value': 'x' * 1_048_576}, config={'callbacks': [handler]})
        actions = [c.args[0] for c in recorded.call_args_list
                   if (c.args[0].output or {}).get('status') == 'success'
                   and c.args[0].step_name == 'local_tool']
        assert len(actions) == 1
        assert actions[0].kind.value == 'step.resource'
        assert actions[0].properties['data'] == {'classification': 'secret'}
        assert bodies == ['small']
    finally:
        kv.runner.stop()
