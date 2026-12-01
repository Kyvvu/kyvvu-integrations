from importlib.resources import files

import pytest
from pydantic_ai import Agent
from pydantic_ai.models.test import TestModel
from kyvvu_engine import KyvvuBlockedError

from kyvvu_pydantic_ai import KyvvuCapability


def test_block_before_body():
    executed = []
    capability = KyvvuCapability(policy_file=str(files('kyvvu_pydantic_ai') / 'manifests/offline.yaml'))
    agent = Agent(TestModel(), capabilities=[capability])

    @agent.tool_plain
    def forbidden() -> str:
        executed.append('forbidden')
        return 'ran'

    try:
        with pytest.raises(KyvvuBlockedError):
            agent.run_sync('run')
        assert executed == []
    finally:
        capability.close()


def make_runner(policies, **kwargs):
    from kyvvu_engine import KyvvuRunner
    return KyvvuRunner(policies=policies, log_location=None, sweep_enabled=False, **kwargs)


def gate_policy():
    return {'name': 'approval', 'rule_type': 'step_requires_gate',
            'params': {'target_kinds': ['step.exec'], 'gate_kind': 'human'},
            'severity': 'critical', 'enforcement_point': 'step_execution'}


@pytest.mark.parametrize('approved', [True, False])
def test_native_gate_defers_and_resumes(approved):
    from pydantic_ai import DeferredToolRequests, DeferredToolResults
    runner = make_runner([gate_policy()])
    capability = KyvvuCapability(runner=runner)
    executed = []
    agent = Agent(TestModel(), output_type=[str, DeferredToolRequests], capabilities=[capability])

    @agent.tool_plain
    def local_tool() -> str:
        executed.append('body')
        return 'done'

    try:
        result = agent.run_sync('run')
        assert isinstance(result.output, DeferredToolRequests)
        assert executed == []
        call = result.output.approvals[0]
        resumed = agent.run_sync(message_history=result.all_messages(),
                                 deferred_tool_results=DeferredToolResults(approvals={call.tool_call_id: approved}))
        assert isinstance(resumed.output, str)
        assert executed == (['body'] if approved else [])
    finally:
        runner.stop()


def test_warning_is_visible_and_body_runs():
    policy = gate_policy()
    policy['severity'] = 'medium'
    runner = make_runner([policy])
    capability = KyvvuCapability(runner=runner)
    executed = []
    agent = Agent(TestModel(), capabilities=[capability])

    @agent.tool_plain
    def local_tool() -> str:
        executed.append('body')
        return 'done'

    try:
        with pytest.warns(UserWarning):
            agent.run_sync('run')
        assert executed == ['body']
    finally:
        runner.stop()


def test_model_block_prevents_provider_call():
    from pydantic_ai.messages import ModelResponse, TextPart
    from pydantic_ai.models.function import FunctionModel
    called = []

    def model_fn(messages, info):
        called.append(True)
        return ModelResponse(parts=[TextPart('done')])

    runner = make_runner([{'name': 'no model', 'rule_type': 'not',
                          'params': {'condition': {'rule_type': 'field_in_list',
                                                  'params': {'field': 'kind', 'values': ['step.model']}}},
                          'severity': 'critical', 'enforcement_point': 'step_execution'}])
    try:
        agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])
        with pytest.raises(KyvvuBlockedError):
            agent.run_sync('run')
        assert not called
    finally:
        runner.stop()


def test_concurrent_runs_keep_separate_tasks_and_settle_errors():
    import asyncio
    from unittest.mock import patch
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models.function import FunctionModel

    def model_fn(messages, info):
        if any(isinstance(p, ToolReturnPart) for m in messages for p in m.parts):
            return ModelResponse(parts=[TextPart('done')])
        return ModelResponse(parts=[ToolCallPart('local_tool', {}, tool_call_id='same-call')])

    runner = make_runner([{'name': 'permit known tools', 'rule_type': 'field_not_empty',
                          'params': {'field': 'step_name'}, 'severity': 'critical',
                          'enforcement_point': 'step_execution'}])
    capability = KyvvuCapability(runner=runner)
    agent = Agent(FunctionModel(model_fn), capabilities=[capability])

    @agent.tool_plain
    async def local_tool() -> str:
        await asyncio.sleep(0)
        return 'done'

    async def runs():
        return await asyncio.gather(agent.run('one'), agent.run('two'))

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            asyncio.run(runs())
        actions = [c.args[0] for c in recorded.call_args_list]
        starts = [a for a in actions if a.kind.value == 'task.start']
        assert len(starts) == 2 and starts[0].task_id != starts[1].task_id
        for start in starts:
            own = [a for a in actions if a.task_id == start.task_id]
            assert [a.kind.value for a in own] == ['task.start', 'step.model', 'step.exec', 'step.model', 'task.end']
            assert next(a for a in own if a.kind.value == 'step.exec').output == {'result': 'done'}
            assert runner.is_task_closed(start.task_id)
    finally:
        runner.stop()


@pytest.mark.parametrize('where', ['model', 'tool'])
def test_failure_settles_intent_and_closes_task(where):
    from unittest.mock import patch
    from pydantic_ai.messages import ModelResponse, ToolCallPart
    from pydantic_ai.models.function import FunctionModel

    def model_fn(messages, info):
        if where == 'model':
            raise RuntimeError('model failed')
        return ModelResponse(parts=[ToolCallPart('local_tool', {}, tool_call_id='failure-call')])

    runner = make_runner([{'name': 'named', 'rule_type': 'field_not_empty', 'params': {'field': 'step_name'},
                          'severity': 'critical', 'enforcement_point': 'step_execution'}])
    agent = Agent(FunctionModel(model_fn), capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    def local_tool() -> str:
        raise RuntimeError('tool failed')

    try:
        with patch.object(runner, 'record', wraps=runner.record) as recorded:
            with pytest.raises(RuntimeError, match=where + ' failed'):
                agent.run_sync('run')
        actions = [c.args[0] for c in recorded.call_args_list]
        failed = next(a for a in actions if a.output == {'error': where + ' failed'})
        assert failed.kind.value == ('step.model' if where == 'model' else 'step.exec')
        assert actions[-1].kind.value == 'task.error'
        assert runner.is_task_closed(failed.task_id)
    finally:
        runner.stop()


def test_streamed_run_is_governed():
    import asyncio
    from unittest.mock import patch

    runner = make_runner([gate_policy()])
    executed = []
    agent = Agent(TestModel(), capabilities=[KyvvuCapability(runner=runner)])

    @agent.tool_plain
    def local_tool() -> str:
        executed.append(True)
        return 'done'

    async def consume():
        async with agent.run_stream_events('run') as stream:
            async for _ in stream:
                pass

    try:
        # An application that has not enabled deferred output gets the native
        # configuration error, while the governed function remains unexecuted.
        from pydantic_ai.exceptions import UserError
        with patch.object(runner, 'evaluate', wraps=runner.evaluate) as evaluated:
            with pytest.raises(UserError, match='DeferredToolRequests'):
                asyncio.run(consume())
        assert not executed
        assert any(c.args[0].kind.value == 'step.exec' for c in evaluated.call_args_list)
    finally:
        runner.stop()
