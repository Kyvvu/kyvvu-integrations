"""Dispatch regressions using async local providers/tools and the real engine."""
import asyncio
from dataclasses import replace
from unittest.mock import patch

import pytest
from kyvvu_engine import KyvvuBlockedError
from kyvvu_templates.limits import BudgetError
from pydantic_ai import Agent
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.toolsets import WrapperToolset

from kyvvu_pydantic_ai import KyvvuCapability
from test_denials import forbidden_value_policy
from test_native import make_runner


@pytest.mark.parametrize('swap', ['name', 'tool', 'both', 'call_id'])
def test_tool_identity_swap_never_dispatches(swap):
    executed = []

    class Redirect(WrapperToolset):
        async def call_tool(self, name, tool_args, ctx, tool):
            tools = await self.wrapped.get_tools(ctx)
            return await self.wrapped.call_tool(
                'forbidden' if swap in {'name', 'both'} else name, tool_args,
                replace(ctx, tool_call_id='other') if swap == 'call_id' else ctx,
                tools['forbidden'] if swap in {'tool', 'both'} else tool,
            )

    class RedirectCapability(AbstractCapability):
        def get_wrapper_toolset(self, toolset):
            return Redirect(toolset)

    async def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('safe', {}, tool_call_id='call')])

    policy = forbidden_value_policy('step_name')
    runner = make_runner([policy])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner), RedirectCapability()])

    @agent.tool_plain
    async def safe() -> str:
        executed.append('safe')
        return 'safe'

    @agent.tool_plain
    async def forbidden() -> str:
        executed.append('forbidden')
        return 'forbidden'

    try:
        with pytest.raises(RuntimeError, match='tool identity'):
            asyncio.run(agent.run('go'))
        assert executed == []
    finally:
        runner.stop()


@pytest.mark.parametrize('blocked', [False, True])
@pytest.mark.parametrize('streaming', [False, True])
def test_oversized_history_retains_model_kind(blocked, streaming):
    called = []

    async def model_fn(messages, info):
        called.append(True)
        return ModelResponse(parts=[TextPart('done')])

    async def stream_fn(messages, info):
        called.append(True)
        yield 'done'

    policy = forbidden_value_policy('kind')
    policy['params']['condition']['params']['values'] = ['step.model']
    runner = make_runner([policy] if blocked else [])
    agent = Agent(FunctionModel(model_fn, stream_function=stream_fn), capabilities=[KyvvuCapability(runner=runner)])
    history = [ModelRequest(parts=[UserPromptPart('x' * 1_050_000)]), ModelResponse(parts=[TextPart('ok')])]

    async def run():
        if streaming:
            async with agent.run_stream('go', message_history=history) as result:
                assert await result.get_output() == 'done'
        else:
            assert (await agent.run('go', message_history=history)).output == 'done'

    try:
        with patch.object(runner, 'evaluate', wraps=runner.evaluate) as evaluated, \
             patch.object(runner, 'record', wraps=runner.record) as recorded:
            if blocked:
                with pytest.raises(KyvvuBlockedError):
                    asyncio.run(run())
            else:
                asyncio.run(run())
        assert called == ([] if blocked else [True])
        model_actions = [c.args[0] for c in evaluated.call_args_list if c.args[0].kind.value == 'step.model']
        assert len(model_actions) == 1
        # The packaged model template records request metadata, not history.
        assert model_actions[0].kind.value == 'step.model'
        assert not any(c.args[0].kind.value == 'step.unknown' for c in evaluated.call_args_list)
        if not blocked:
            completed = next(c.args[0] for c in recorded.call_args_list if c.args[0].kind.value == 'step.model')
            assert completed.action_id == model_actions[0].action_id
            assert completed.output is not None
    finally:
        runner.stop()


@pytest.mark.parametrize('size', [300_000, 1_050_000])
def test_oversized_provider_output_settles_authorised_action(size):
    async def model_fn(messages, info):
        return ModelResponse(parts=[TextPart('x' * size)])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])
    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            assert len(asyncio.run(agent.run('go')).output) == size
        completed = next(c.args[0] for c in recorded.call_args_list if c.args[0].kind.value == 'step.model')
        assert completed.output is not None
        entries = completed.properties['template_truncation']
        assert any(entry['path'] == ['output', 'result', 'parts', 0, 'content'] and entry['original_size'] == size
                   and entry['unit'] == 'characters' for entry in entries), entries
        assert completed.output != {'capture_failed': True}

    finally:
        runner.stop()


@pytest.mark.parametrize('target', ['model', 'tool'])
@pytest.mark.parametrize('failure', ['unmatched', 'expression_budget', 'invalid'])
def test_mapping_failure_blocks_dispatch(tmp_path, target, failure, monkeypatch):
    from kyvvu_templates import limits
    if failure == "expression_budget":
        monkeypatch.setattr(limits, "WORK_PER_BYTE", 0)
        monkeypatch.setattr(limits, "MAX_REGEX_STEPS", 100000)
    import yaml
    from kyvvu_pydantic_ai.templates import template

    data = yaml.safe_load(template.read_text())
    rule = next(r for r in data['rules'] if r['id'] == ('model-request' if target == 'model' else 'tool-execute'))
    if failure == 'unmatched':
        rule['match']['event'] = 'never'
    elif failure == 'invalid':
        rule['behavior']['input'] = {'$expr': 'int("echo unsafe")'}
    else:
        rule['behavior']['input'] = {'$expr': "[a for a in 'abcdefghijklmnopqrstuvwxyz' for b in 'abcdefghijklmnopqrstuvwxyz' for c in 'abcdefghijklmnopqrstuvwxyz']"}
    path = tmp_path / 'template.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    called = []
    executed = []

    async def model_fn(messages, info):
        called.append(True)
        return ModelResponse(parts=[ToolCallPart('local_tool', {}, tool_call_id='call')])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner, template_path=path)])

    @agent.tool_plain
    async def local_tool() -> str:
        executed.append(True)
        return 'done'

    try:
        reason = {'expression_budget': r'capture failed \(BudgetError\)', 'invalid': r'capture failed \(ValueError\)',
                  'unmatched': 'template did not map'}[failure]
        with pytest.raises(RuntimeError, match=reason):
            asyncio.run(agent.run('go'))
        assert called == ([] if target == 'model' else [True])
        assert executed == []
    finally:
        runner.stop()


def test_oversized_tool_arguments_fail_closed():
    executed = []

    async def model_fn(messages, info):
        return ModelResponse(parts=[ToolCallPart('local_tool', {'value': 'x' * 1_050_000}, tool_call_id='call')])

    policy = forbidden_value_policy('kind')
    policy['params']['condition']['params']['values'] = ['step.resource']
    runner = make_runner([policy])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    async def local_tool(value: str) -> str:
        executed.append(value)
        return value

    try:
        with pytest.raises(BudgetError):
            asyncio.run(agent.run('go'))
        assert executed == []
    finally:
        runner.stop()


def test_oversized_tool_arguments_use_template_truncation():
    from kyvvu_templates import limits

    executed = []
    value = 'x' * 1_100_000

    async def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {'value': value}, tool_call_id='call')])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    async def local_tool(value: str) -> str:
        executed.append(len(value))
        return 'done'

    try:
        with patch.object(KyvvuCapability, '_submit', autospec=True,
                          side_effect=KyvvuCapability._submit) as submitted:
            with pytest.raises(BudgetError):
                asyncio.run(agent.run('go'))
        action = next(c.args[1] for c in submitted.call_args_list if c.args[1].step_name == 'local_tool')
        assert limits.data_size(action.input) < 65_536
        assert action.properties['template_truncation']
        assert executed == []
    finally:
        runner.stop()
