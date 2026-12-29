"""Deterministic real Pydantic AI execution for capture replay."""
from pathlib import Path
from typing import Any
from types import SimpleNamespace
from unittest.mock import Mock

from kyvvu_engine import Behavior, KyvvuRunner
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from kyvvu_pydantic_ai import KyvvuCapability


def replay(case: dict[str, Any], path: Path) -> list[Behavior]:
    data = case['input']
    call = case['context'].get('call', {})
    tool_name = call.get('tool_name', 'local_tool')
    args = data.get('args', call.get('args', {'value': 'hello'}))
    runner = Mock(spec=KyvvuRunner)
    runner.ensure_policies.return_value = SimpleNamespace(agent_id=None)
    actions: list[Behavior] = []
    runner.evaluate.side_effect = lambda action, context: actions.append(action)
    runner.record.side_effect = lambda action: actions.append(action)
    capability = KyvvuCapability(runner=runner, template_path=path)

    def model_fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if data.get('model_error'):
            raise RuntimeError('model failed')
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart(tool_name, args, tool_call_id='call-1')])

    agent = Agent(FunctionModel(model_fn), capabilities=[capability])

    def local_tool(value: str) -> str:
        if data.get('tool_error'):
            raise ValueError('tool failed')
        return value

    def run_python_code(code: str) -> str:
        return code

    def run_sql_query(query: str) -> str:
        return query

    def terminal(command: str) -> str:
        return command

    def fetch_page(url: str) -> str:
        return url

    def read_file(file_path: str) -> str:
        return file_path

    for tool in (local_tool, run_python_code, run_sql_query, terminal, fetch_page, read_file):
        agent.tool_plain(tool)

    from pydantic_ai.tools import DeferredToolResults
    if data.get('approved'):
        history: list[ModelMessage] = [
            ModelResponse(parts=[ToolCallPart('local_tool', {'value': 'hello'}, tool_call_id='call-1')]),
        ]
        agent.run_sync(message_history=history, deferred_tool_results=DeferredToolResults(approvals={'call-1': True}))
    else:
        try:
            agent.run_sync('local probe')
        except (ValueError, RuntimeError):
            if not (data.get('tool_error') or data.get('model_error')):
                raise
    return actions
