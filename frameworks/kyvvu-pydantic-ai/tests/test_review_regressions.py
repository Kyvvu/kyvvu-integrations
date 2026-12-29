"""Review reproductions through the real host, async providers and engine."""
import asyncio
from dataclasses import asdict
from unittest.mock import patch

import pytest
from kyvvu_engine import KyvvuBlockedError
from pydantic_ai import Agent
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel

from kyvvu_pydantic_ai import KyvvuCapability
from test_denials import forbidden_value_policy
from test_native import make_runner


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('blocked', [False, True])
def test_large_history_preserves_request_metadata(tmp_path, streaming, blocked):
    import yaml
    from kyvvu_pydantic_ai.templates import template

    data = yaml.safe_load(template.read_text())
    rule = next(r for r in data['rules'] if r['id'] == 'model-request')
    rule['behavior']['input']['parameters'] = {'$expr': "raw['model_request_parameters']"}
    path = tmp_path / 'request.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    entered = []
    headers = {f'X-Header-{i}': 'ok' for i in range(16)}
    headers['X-Target'] = 'forbidden'

    async def model_fn(messages, info):
        entered.append((info.model_settings, [asdict(tool) for tool in info.function_tools]))
        return ModelResponse(parts=[TextPart('done')])

    async def stream_fn(messages, info):
        entered.append((info.model_settings, [asdict(tool) for tool in info.function_tools]))
        yield 'done'

    policy = forbidden_value_policy('input.model_settings.extra_headers.X-Target')
    runner = make_runner([policy] if blocked else [])
    agent = Agent(FunctionModel(model_fn, stream_function=stream_fn, model_name='local'),
                  model_settings={'extra_headers': headers},
                  capabilities=[KyvvuCapability(runner=runner, template_path=path)])

    async def local_tool(value: str) -> str:
        return value

    for i in range(20):
        agent.tool_plain(local_tool, name=f'local_tool_{i}')
    history = [ModelRequest(parts=[UserPromptPart('x' * 1_050_000)]), ModelResponse(parts=[TextPart('ok')])]

    async def run():
        if streaming:
            async with agent.run_stream('go', message_history=history) as result:
                assert await result.get_output() == 'done'
        else:
            assert (await agent.run('go', message_history=history)).output == 'done'

    try:
        with patch.object(runner, 'evaluate', wraps=runner.evaluate) as evaluated:
            if blocked:
                with pytest.raises(KyvvuBlockedError):
                    asyncio.run(run())
            else:
                asyncio.run(run())
        action = next(c.args[0] for c in evaluated.call_args_list if c.args[0].kind.value == 'step.model')
        assert action.input['model_settings'] == {'extra_headers': headers}
        assert action.input['model_name'] == 'local'
        tools = action.input['parameters']['function_tools']
        assert [tool['name'] for tool in tools] == [f'local_tool_{i}' for i in range(20)]
        assert all(tool['parameters_json_schema']['properties'] == {'value': {'type': 'string'}} for tool in tools)
        if entered:
            settings, dispatched_tools = entered[0]
            assert settings == {'extra_headers': headers}
            assert [(t['name'], t['parameters_json_schema']) for t in dispatched_tools] == [
                (t['name'], t['parameters_json_schema']) for t in tools
            ]
        # Uncopied history remains full for conditions and needs no step marker.
        assert 'template_truncation' not in action.properties
        assert len(entered) == (0 if blocked else 1)
    finally:
        runner.stop()


@pytest.mark.parametrize('metadata', ['settings', 'parameters'])
@pytest.mark.parametrize('blocked', [False, True])
def test_oversized_metadata_classified_before_copying(tmp_path, metadata, blocked):
    import yaml
    from kyvvu_pydantic_ai.templates import template
    from kyvvu_templates import limits

    data = yaml.safe_load(template.read_text())
    rule = next(r for r in data['rules'] if r['id'] == 'model-request')
    value_expr = "raw['model_settings']['user']" if metadata == 'settings' else (
        "raw['model_request_parameters']['function_tools'][0]['description']"
    )
    rule['behavior']['properties']['classification'] = {
        '$expr': f"'forbidden' if {value_expr}.endswith('forbidden') else 'public'",
    }
    rule['behavior']['input']['parameters'] = {'$expr': "raw['model_request_parameters']"}
    path = tmp_path / 'metadata.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    entered = []
    value = 'x' * 1_050_000 + 'forbidden'

    async def model_fn(messages, info):
        entered.append(info.model_settings['user'] if metadata == 'settings' else info.function_tools[0].description)
        return ModelResponse(parts=[TextPart('done')])

    runner = make_runner([forbidden_value_policy('properties.classification')] if blocked else [])
    agent = Agent(FunctionModel(model_fn),
                  model_settings={'user': value} if metadata == 'settings' else None,
                  capabilities=[KyvvuCapability(runner=runner, template_path=path)])

    async def local_tool(value: str) -> str:
        return value

    if metadata == 'parameters':
        agent.tool_plain(local_tool, description=value)
    try:
        with patch.object(KyvvuCapability, '_submit', autospec=True,
                          side_effect=KyvvuCapability._submit) as submitted:
            with pytest.raises(limits.BudgetError):
                asyncio.run(agent.run('go'))
        action = next(c.args[1] for c in submitted.call_args_list if c.args[1].kind.value == 'step.model')
        assert action.properties['classification'] == 'forbidden'
        assert action.properties['template_truncation']
        assert limits.data_size(action.input) < 65_536
        assert entered == []
    finally:
        runner.stop()


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('wrapped', [False, True])
def test_native_fallback_fails_closed_before_any_attempt(streaming, wrapped):
    from pydantic_ai.models.fallback import FallbackModel
    from pydantic_ai.models.wrapper import WrapperModel

    entered = []

    async def primary(messages, info):
        entered.append('primary')
        raise RuntimeError('primary failed')

    async def secondary(messages, info):
        entered.append('forbidden')
        return ModelResponse(parts=[TextPart('done')])

    async def primary_stream(messages, info):
        entered.append('primary')
        raise RuntimeError('primary failed')
        yield 'unreachable'

    async def secondary_stream(messages, info):
        entered.append('forbidden')
        yield 'done'

    model = FallbackModel(
        FunctionModel(primary, stream_function=primary_stream, model_name='primary'),
        FunctionModel(secondary, stream_function=secondary_stream, model_name='forbidden'),
        fallback_on=(RuntimeError,),
    )
    runner = make_runner([forbidden_value_policy('input.model_name')])
    agent = Agent(WrapperModel(model) if wrapped else model, capabilities=[KyvvuCapability(runner=runner)])

    async def run():
        if streaming:
            async with agent.run_stream('go') as result:
                await result.get_output()
        else:
            await agent.run('go')

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            with pytest.raises(RuntimeError, match='FallbackModel'):
                asyncio.run(run())
        assert entered == []
        assert recorded.call_args_list[-1].args[0].kind.value == 'task.error'
    finally:
        runner.stop()


@pytest.mark.parametrize('recovery', ['run', 'model', 'tool'])
def test_evaluation_exception_survives_recovery(tmp_path, recovery):
    import yaml
    from pydantic_ai.capabilities import Hooks
    from pydantic_ai.messages import ToolCallPart, ToolReturnPart
    from pydantic_ai.run import AgentRunResult
    from kyvvu_pydantic_ai.templates import template

    data = yaml.safe_load(template.read_text())
    rule = next(r for r in data['rules'] if r['id'] == ('tool-execute' if recovery == 'tool' else 'model-request'))
    rule['behavior']['meta'] = {'kyvvu.invalid': True}
    path = tmp_path / 'invalid.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    entered = []
    executed = []
    recovered = []
    hooks = Hooks()

    async def recover(ctx, *, error, **kwargs):
        recovered.append(error)
        if recovery == 'run':
            return AgentRunResult(output='fallback success')
        if recovery == 'model':
            return ModelResponse(parts=[TextPart('fallback success')])
        return 'fallback success'

    getattr(hooks.on, {'run': 'run_error', 'model': 'model_request_error',
                       'tool': 'tool_execute_error'}[recovery])(recover)

    async def model_fn(messages, info):
        entered.append(True)
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {}, tool_call_id='call')])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner, template_path=path), hooks])

    @agent.tool_plain
    async def local_tool() -> str:
        executed.append(True)
        return 'done'

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            with pytest.raises(ValueError, match='reserved') as denied:
                asyncio.run(agent.run('go'))
        assert recovered == [denied.value]
        assert entered == ([True] if recovery == 'tool' else [])
        assert executed == []
        actions = [c.args[0] for c in recorded.call_args_list]
        assert [a.kind.value for a in actions if a.kind.value.startswith('task.')] == ['task.start', 'task.error']
        assert actions[-1].properties['error_type'] == 'ValueError'
        assert runner.is_task_closed(actions[0].task_id)
    finally:
        runner.stop()


@pytest.mark.parametrize('streaming', [False, True])
@pytest.mark.parametrize('rejection', ['policy', 'evaluation'])
def test_blocked_start_records_attempt_and_terminal(tmp_path, streaming, rejection):
    import yaml
    from kyvvu_pydantic_ai.templates import template

    data = yaml.safe_load(template.read_text())
    start = next(r for r in data['rules'] if r['id'] == 'run-start')
    start['behavior']['meta'] = {'source': 'caller'}
    if rejection == 'evaluation':
        start['behavior']['meta']['kyvvu.invalid'] = True
    path = tmp_path / 'start.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    entered = []

    async def model_fn(messages, info):
        entered.append(True)
        return ModelResponse(parts=[TextPart('done')])

    async def stream_fn(messages, info):
        entered.append(True)
        yield 'done'

    policy = forbidden_value_policy('kind')
    policy['params']['condition']['params']['values'] = ['task.start']
    runner = make_runner([policy] if rejection == 'policy' else [])
    agent = Agent(FunctionModel(model_fn, stream_function=stream_fn),
                  capabilities=[KyvvuCapability(runner=runner, template_path=path)])

    async def run():
        if streaming:
            async with agent.run_stream('go') as result:
                await result.get_output()
        else:
            await agent.run('go')

    try:
        with patch.object(runner, 'evaluate', wraps=runner.evaluate) as evaluated, \
             patch.object(runner, 'record', wraps=runner.record) as recorded, \
             patch.object(runner, 'end_task', wraps=runner.end_task) as ended:
            with pytest.raises(KyvvuBlockedError if rejection == 'policy' else ValueError):
                asyncio.run(run())
        actions = [c.args[0] for c in recorded.call_args_list]
        assert [a.kind.value for a in actions] == ['task.start', 'task.error']
        assert actions[0].properties['start_rejected'] is True
        assert actions[0].meta == {'source': 'caller'}
        assert actions[-1].properties['error_type'] == ('KyvvuBlockedError' if rejection == 'policy' else 'ValueError')
        assert len(evaluated.call_args_list) == 1
        ended.assert_called_once_with(actions[0].task_id, actions[0].agent_id)
        assert runner.is_task_closed(actions[0].task_id)
        assert entered == []
    finally:
        runner.stop()


def test_uncapturable_start_does_not_end_an_unstarted_task(tmp_path):
    import yaml
    from kyvvu_pydantic_ai.templates import template

    data = yaml.safe_load(template.read_text())
    next(r for r in data['rules'] if r['id'] == 'run-start')['match']['event'] = 'never'
    path = tmp_path / 'no-start.yaml'
    path.write_text(yaml.safe_dump(data, sort_keys=False))
    entered = []

    async def model_fn(messages, info):
        entered.append(True)
        return ModelResponse(parts=[TextPart('done')])

    runner = make_runner([])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner, template_path=path)])
    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded, \
             patch.object(runner, 'end_task', wraps=runner.end_task) as ended:
            with pytest.raises(RuntimeError, match='template did not map'):
                asyncio.run(agent.run('go'))
        recorded.assert_not_called()
        ended.assert_not_called()
        assert entered == []
    finally:
        runner.stop()
