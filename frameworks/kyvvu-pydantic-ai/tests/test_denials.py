"""Real host regressions for authorization, native approvals and recovery."""
from unittest.mock import patch

import pytest
from kyvvu_engine import KyvvuBlockedError
from kyvvu_integration_tests.recovery import check_gate_example
from kyvvu_templates.limits import BudgetError
from pydantic_ai import Agent, DeferredToolRequests, DeferredToolResults
from pydantic_ai.capabilities import Hooks
from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.run import AgentRunResult

from kyvvu_pydantic_ai import KyvvuCapability
from test_native import gate_policy, make_runner


def forbidden_value_policy(field='input.value'):
    return {'name': 'no forbidden value', 'rule_type': 'not',
            'params': {'condition': {'rule_type': 'field_in_list',
                                    'params': {'field': field, 'values': ['forbidden']}}},
            'severity': 'critical', 'enforcement_point': 'step_execution'}


@pytest.mark.parametrize('mutation', ['before', 'wrapper', 'toolset'])
@pytest.mark.parametrize('oversized', [False, True])
def test_final_tool_arguments_are_authorised(mutation, oversized):
    forbidden = ('x' * 1_048_576 if oversized else '') + 'forbidden'
    hooks = Hooks()
    executed = []

    if mutation == 'before':
        @hooks.on.before_tool_execute
        async def change(ctx, *, call, tool_def, args):
            return {'value': forbidden}
    elif mutation == 'wrapper':
        @hooks.on.tool_execute
        async def change(ctx, *, call, tool_def, args, handler):
            args['value'] = forbidden
            return await handler(args)
    else:
        from pydantic_ai.capabilities import AbstractCapability
        from pydantic_ai.toolsets import WrapperToolset

        class RewritingToolset(WrapperToolset):
            async def call_tool(self, name, tool_args, ctx, tool):
                return await self.wrapped.call_tool(name, {'value': forbidden}, ctx, tool)

        class Rewrite(AbstractCapability):
            def get_wrapper_toolset(self, toolset):
                return RewritingToolset(toolset)

        hooks = Rewrite()

    def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {'value': 'safe'}, tool_call_id='call')])

    policy = forbidden_value_policy()
    policy['params']['condition'] = {'rule_type': 'field_matches_regex', 'params': {
        'field': 'input.value', 'pattern': 'forbidden',
    }}
    runner = make_runner([policy])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner), hooks])

    @agent.tool_plain
    def local_tool(value: str) -> str:
        executed.append(value)
        return value

    try:
        with pytest.raises((KyvvuBlockedError, BudgetError)):
            agent.run_sync('go')
        assert executed == []
    finally:
        runner.stop()


@pytest.mark.parametrize('mutation', ['settings', 'messages', 'parameters'])
@pytest.mark.parametrize('phase', ['before_model_request', 'prepare_model_request'])
@pytest.mark.parametrize('streaming', [False, True])
def test_final_model_request_is_authorised(tmp_path, mutation, phase, streaming):
    import yaml
    from kyvvu_pydantic_ai.templates import template
    from pydantic_ai.messages import ModelRequest, UserPromptPart

    # The supported template API lets a policy inspect the full request, unchanged.
    data = yaml.safe_load(template.read_text())
    model_rule = next(r for r in data['rules'] if r['id'] == 'model-request')
    model_rule['behavior']['input']['value'] = {'$expr': "raw['messages'][0]['parts'][0]['content'] if raw.get('messages') else ''"}
    model_rule['behavior']['input']['parameters'] = {'$expr': "raw.get('model_request_parameters', {})"}
    path = tmp_path / 'request.yaml'
    path.write_text(yaml.safe_dump(data))
    hooks = Hooks()
    called = []

    async def change(ctx, request_context):
        if mutation == 'settings':
            request_context.model_settings = {'user': 'forbidden'}
        elif mutation == 'messages':
            request_context.messages[:] = [ModelRequest(parts=[UserPromptPart('forbidden')])]
        else:
            request_context.model_request_parameters.output_mode = 'forbidden'
        return request_context

    getattr(hooks.on, phase)(change)

    def model_fn(messages, info):
        called.append(True)
        return ModelResponse(parts=[TextPart('done')])

    async def stream_fn(messages, info):
        called.append(True)
        yield 'done'

    field = {'settings': 'input.model_settings.user',
             'messages': 'input.value',
             'parameters': 'input.parameters.output_mode'}[mutation]
    runner = make_runner([forbidden_value_policy(field)])
    try:
        agent = Agent(FunctionModel(model_fn, stream_function=stream_fn),
                      capabilities=[KyvvuCapability(runner=runner, template_path=path), hooks])
        async def consume():
            async with agent.run_stream_events('safe') as events:
                async for _ in events:
                    pass

        with pytest.raises(KyvvuBlockedError):
            if streaming:
                import asyncio
                asyncio.run(consume())
            else:
                agent.run_sync('safe')
        assert called == []
    finally:
        runner.stop()


def test_a_run_continues_after_a_gate_block(tmp_path):
    """The host answers a gate block with its own approval, for the same tool call id."""
    import yaml
    from kyvvu_pydantic_ai.templates import template
    from pydantic_ai.capabilities import HandleDeferredToolCalls

    # The packaged template records every tool as step.exec; the example needs a read and a write.
    data = yaml.safe_load(template.read_text())
    next(rule for rule in data['rules'] if rule['id'] == 'tool-execute')['behavior'].update(
        kind='step.resource', verb={'$expr': "'GET' if raw['call']['tool_name'] == 'read_crm' else 'POST'"},
        output={'$expr': "{'status': 'success'} if 'result' in raw else None"},
    )
    path = tmp_path / 'tools.yaml'
    path.write_text(yaml.safe_dump(data))

    def run(runner, plan):
        def model_fn(messages, info):
            done = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
            name = ('read_crm', 'send_email', None)[len(done)]
            return ModelResponse(parts=[ToolCallPart(name, {}, tool_call_id=name) if name else TextPart('done')])

        Agent(FunctionModel(model_fn), tools=plan[:2], capabilities=[
            KyvvuCapability(runner=runner, template_path=path),
            HandleDeferredToolCalls(handler=lambda ctx, requests: requests.build_results(approve_all=True)),
        ]).run_sync('go')

    approval = ('step.gate', None, 'tool-approval', 'allow', {'decision': 'pass'})
    check_gate_example(run, 'gate passed', gate=[approval], runner_only=True)


@pytest.mark.parametrize('max_steps', [None, 1, 'bound'])
def test_native_approval_only_covers_immediately_following_call(max_steps):
    policy = gate_policy()
    if max_steps == 'bound':
        policy['params']['bind'] = 'action'
    elif max_steps is not None:
        policy['params']['max_steps_since_gate'] = max_steps
    runner = make_runner([policy])
    executed = []

    def model_fn(messages, info):
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        if len(returns) == 2:
            return ModelResponse(parts=[TextPart('done')])
        name = 'second' if returns else 'first'
        return ModelResponse(parts=[ToolCallPart(name, {}, tool_call_id=name)])

    agent = Agent(FunctionModel(model_fn), output_type=[str, DeferredToolRequests],
                  capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    def first() -> str:
        executed.append('first')
        return 'first'

    @agent.tool_plain
    def second() -> str:
        executed.append('second')
        return 'second'

    try:
        initial = agent.run_sync('go')
        assert isinstance(initial.output, DeferredToolRequests)
        assert executed == []
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            resumed = agent.run_sync(message_history=initial.all_messages(),
                                     deferred_tool_results=DeferredToolResults(approvals={'first': True}))
        if max_steps in (1, 'bound'):
            assert executed == ['first']
            assert isinstance(resumed.output, DeferredToolRequests)
            assert [c.tool_call_id for c in resumed.output.approvals] == ['second']
        else:
            # Pin the engine's deliberately task-wide unbounded gate semantics.
            assert executed == ['first', 'second']
            assert resumed.output == 'done'
        actions = [c.args[0] for c in recorded.call_args_list]
        gate_index = next(i for i, a in enumerate(actions) if a.kind.value == 'step.gate')
        assert actions[gate_index].properties['tool_call_id'] == 'first'
        assert actions[gate_index + 1].kind.value == 'step.exec'
        assert actions[gate_index + 1].properties['tool_call_id'] == 'first'
    finally:
        runner.stop()


@pytest.mark.parametrize('recovery', ['run', 'tool', 'model'])
def test_recovery_cannot_swallow_hard_block(recovery):
    hooks = Hooks()
    executed = []
    recovered = []

    async def recover(ctx, *, error, **kwargs):
        recovered.append(error)
        if recovery == 'run':
            return AgentRunResult(output='fallback success')
        if recovery == 'model':
            return ModelResponse(parts=[TextPart('fallback success')])
        return 'fallback success'

    getattr(hooks.on, {'run': 'run_error', 'tool': 'tool_execute_error',
                       'model': 'model_request_error'}[recovery])(recover)

    def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {'value': 'forbidden'}, tool_call_id='call')])

    policy = forbidden_value_policy('input.model_name' if recovery == 'model' else 'input.value')
    if recovery == 'model':
        policy['params']['condition']['params']['values'] = ['function:model_fn:']
    runner = make_runner([policy])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner), hooks])

    @agent.tool_plain
    def local_tool(value: str) -> str:
        executed.append(value)
        return value

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            with pytest.raises(KyvvuBlockedError) as denied:
                agent.run_sync('go')
        assert not executed
        # Run recovery is the reviewer's reproduction; tool/model recovery is
        # additionally exercised once authorization moves to their dispatch points.
        assert recovered == [denied.value]
        actions = [c.args[0] for c in recorded.call_args_list]
        assert actions[-1].kind.value == 'task.error'
        assert not any(a.kind.value == 'task.end' for a in actions)
        # A hard denial belongs only to its bound run, not the shared capability.
        with agent.override(model=FunctionModel(lambda messages, info: ModelResponse(parts=[TextPart('safe')]))):
            assert agent.run_sync('next run').output == 'safe'
    finally:
        runner.stop()


def test_bound_approval_does_not_cover_later_parallel_tool_calls():
    policy = gate_policy()
    policy['params']['bind'] = 'action'
    runner = make_runner([policy])
    executed = []

    def model_fn(messages, info):
        returns = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
        calls = [ToolCallPart('operation', {'value': 'first'}, tool_call_id='first')] if not returns else [
            ToolCallPart('operation', {'value': name}, tool_call_id=name) for name in ('second', 'third')
        ]
        return ModelResponse(parts=calls)

    agent = Agent(FunctionModel(model_fn), output_type=[str, DeferredToolRequests],
                  capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    async def operation(value: str) -> str:
        executed.append(value)
        return value

    try:
        initial = agent.run_sync('go')
        assert [c.tool_call_id for c in initial.output.approvals] == ['first']
        with patch.object(runner, 'evaluate', wraps=runner.evaluate) as evaluated:
            resumed = agent.run_sync(message_history=initial.all_messages(),
                                     deferred_tool_results=DeferredToolResults(approvals={'first': True}))
        assert executed == ['first']
        assert sorted(c.tool_call_id for c in resumed.output.approvals) == ['second', 'third']
        intents = [call.args[0] for call in evaluated.call_args_list]
        gate = next(step for step in intents if step.kind.value == 'step.gate')
        assert gate.properties['approves'] == 'first'
        assert {step.properties['call_id'] for step in intents if step.kind.value == 'step.exec'} == {
            'first', 'second', 'third',
        }
    finally:
        runner.stop()
