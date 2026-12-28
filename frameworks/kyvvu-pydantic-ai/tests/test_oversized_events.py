"""D: a real agent denies oversized final tool input and closes with task.error."""
import asyncio

import pytest
from unittest.mock import patch

from pydantic_ai import Agent
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from kyvvu_templates.limits import BudgetError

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
            assert asyncio.run(agent.run('go')).output == 'done'
            value = 'x' * 1_048_576 + 'FORBIDDEN'
            with pytest.raises(BudgetError, match='Full policy payload'):
                asyncio.run(agent.run('go'))
        [small] = [c.args[0] for c in recorded.call_args_list if c.args[0].step_name == 'local_tool']
        assert small.kind.value == 'step.resource'
        assert small.properties['call_id'] == 'call'
        assert bodies == ['small']
        assert recorded.call_args_list[-1].args[0].kind.value == 'task.error'
    finally:
        runner.stop()
