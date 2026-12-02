"""D: a real agent/tool retains classification in bounded recorded payloads."""
import asyncio
from unittest.mock import patch

from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from kyvvu_templates import limits

from kyvvu_pydantic_ai import KyvvuCapability
from test_native import make_runner


def test_oversized_event_keeps_kind():
    bodies = []
    value = 'small'

    async def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {'value': value}, tool_call_id='call')])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    async def local_tool(value: str) -> str:
        bodies.append(value)
        return 'done'

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            for value in ('small', 'x' * 1_048_576):
                assert asyncio.run(agent.run('go')).output == 'done'
        small, large = [c.args[0] for c in recorded.call_args_list if c.args[0].step_name == 'local_tool']
        assert large.kind == small.kind
        assert large.kind.value == 'step.exec'
        assert large.verb == small.verb
        assert large.properties.get('data') == small.properties.get('data')
        assert large.properties['call_id'] == 'call'
        assert 'template_truncation' not in small.properties
        assert large.properties['template_truncation']
        assert limits.data_size(large.input) < 65_536
        assert bodies == ['small', 'x' * 1_048_576]
    finally:
        runner.stop()
