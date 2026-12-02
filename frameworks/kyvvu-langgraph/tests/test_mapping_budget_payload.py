"""Native tool dispatch uses full selection and bounded recorded input."""
from unittest.mock import MagicMock

import pytest
from kyvvu import Kyvvu
from kyvvu_engine import Action, EvalResult
from kyvvu_templates import limits
from langchain_core.tools import tool
from langgraph.graph import StateGraph, START, END
from kyvvu_langgraph import KyvvuLangGraphHandler


@pytest.mark.parametrize('exhausted', [False, True, 'invalid'])
def test_native_tool_mapping_boundary(monkeypatch, exhausted):
    kv = Kyvvu(agent_id='agent', api_key='', policies=[], log_location='none')
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0)
    kv._runner = runner
    handler = KyvvuLangGraphHandler(kv)
    executed = []

    @tool
    def local_tool(value: str) -> str:
        """Return the input size."""
        executed.append(True)
        return str(len(value))

    def dispatch(value, config):
        if exhausted == 'invalid':
            from kyvvu_templates import BehaviorTemplate
            original = BehaviorTemplate.match
            def match(template, context, **kwargs):
                template = template.overlay({'format_version': 2, 'context': {
                    'invalid': {'$expr': 'int("echo unsafe")'},
                }, 'rules': []})
                return original(template, context, **kwargs)
            monkeypatch.setattr(BehaviorTemplate, 'match', match)
        elif exhausted:
            monkeypatch.setattr(limits, 'MAX_REGEX_STEPS', 0)
            monkeypatch.setattr(limits, 'WORK_PER_BYTE', 0)
        return local_tool.invoke(value, config=config)

    builder = StateGraph(dict)
    builder.add_node('tool', lambda state, config: {'result': dispatch(state, config)})
    builder.add_edge(START, 'tool')
    builder.add_edge('tool', END)
    governed = builder.compile()

    if exhausted:
        with pytest.raises(ValueError, match='invalid literal' if exhausted == 'invalid' else 'budget'):
            governed.invoke({'value': 'x' * 1_048_576}, config={'callbacks': [handler]})
        assert executed == []
    else:
        assert governed.invoke({'value': 'x' * 1_048_576}, config={'callbacks': [handler]})['result'] == '1048576'
        action = next(c.args[0] for c in runner.evaluate.call_args_list if c.args[0].kind.value == 'step.resource')
        assert limits.data_size(action.input) < 65_536
        assert action.properties['template_truncation']
        assert executed == [True]
