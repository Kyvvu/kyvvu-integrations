"""Decorator enforcement at the actual function boundary and task terminal."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from functools import wraps
from unittest.mock import patch
import pytest
from kyvvu import Kyvvu, KyvvuBlockedError, ActionKind
from kyvvu_engine import Behavior
from kyvvu_integration_tests.recovery import GATE_SITUATIONS, Sink, check_gate_example


def client():
    kv = Kyvvu(agent_id='enforcement', api_key='', log_location='none', policies=[{
        'name': 'forbidden', 'rule_type': 'not', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'condition': {
            'rule_type': 'field_matches_regex', 'params': {'field': 'input.value', 'pattern': 'FORBIDDEN'},
        }},
    }])
    sink = Sink()
    kv.runner._exporters.append(sink)
    return kv, sink


@pytest.mark.parametrize('oversized', [False, True])
def test_transforming_decorator_must_be_outside_kyvvu(oversized):
    kv, sink = client()
    bodies = []

    def transform(fn):
        @wraps(fn)
        def wrapped(value):
            return fn(('x' * 1_048_576 if oversized else '') + 'FORBIDDEN')
        return wrapped

    @transform
    @kv.step(ActionKind.step_exec)
    def operation(value):
        bodies.append(value)

    try:
        kv.start_task()
        with pytest.raises(KyvvuBlockedError) as caught:
            operation('safe')
        kv.error_task(error=caught.value)
        kv.runner.flush()
        assert not bodies
        assert sink.steps[-1]['kind'] == 'task.error'
    finally:
        kv.runner.stop()


def test_caught_hard_block_cannot_end_as_success():
    kv, sink = client()
    bodies = []

    @kv.step(ActionKind.step_exec)
    def operation(value):
        bodies.append(value)

    try:
        kv.start_task()
        with pytest.raises(KyvvuBlockedError) as denied:
            operation('FORBIDDEN')
        with pytest.raises(KyvvuBlockedError) as terminal:
            kv.end_task()
        assert terminal.value is denied.value
        kv.runner.flush()
        assert not bodies
        assert sink.steps[-1]['kind'] == 'task.error'
        assert not any(s['kind'] == 'task.end' for s in sink.steps)
    finally:
        kv.runner.stop()


@pytest.mark.parametrize('situation', GATE_SITUATIONS)
def test_a_task_continues_after_a_gate_block(situation):
    def run(kv, plan):
        kv.start_task()
        for step in plan:
            if step.__name__ != 'pass_gate':
                step = kv.step('step.resource', 'GET' if step.__name__ == 'read_crm' else 'POST')(step)
            with suppress(KyvvuBlockedError):
                step()
        kv.end_task()

    check_gate_example(run, situation)


def test_action_bound_gate():
    kv = Kyvvu(agent_id='bound', api_key='', log_location='none', policies=[{
        'name': 'approval', 'rule_type': 'step_requires_gate', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {
            'target_kinds': ['step.exec'], 'gate_kind': 'human', 'bind': 'action',
        },
    }])
    bodies = []

    @kv.step(ActionKind.step_gate, properties={'approves': 'first'})
    def approve():
        return True

    @kv.step(ActionKind.step_exec, properties={'call_id': 'first'})
    def first():
        bodies.append('first')

    @kv.step(ActionKind.step_exec, properties={'call_id': 'second'})
    def second():
        bodies.append('second')

    try:
        kv.start_task()
        approve()
        first()
        with pytest.raises(KyvvuBlockedError):
            second()
        assert bodies == ['first']
        kv.error_task()
    finally:
        kv.runner.stop()


def test_validate_call_order_is_checked():
    from pydantic import validate_call
    kv, _ = client()
    try:
        @validate_call
        def operation(value: str):
            return value

        with pytest.raises(TypeError, match='inside @validate_call'):
            kv.step(ActionKind.step_exec)(operation)
    finally:
        kv.runner.stop()


def test_action_bound_gate_with_interleaved_async_calls():
    import asyncio
    kv = Kyvvu(agent_id='parallel-bound', api_key='', log_location='none', policies=[{
        'name': 'approval', 'rule_type': 'step_requires_gate', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {
            'target_kinds': ['step.exec'], 'gate_kind': 'human', 'bind': 'action',
        },
    }])
    bodies = []

    @kv.step(ActionKind.step_gate, properties={'approves': 'first'})
    def approve():
        return True

    @kv.step(ActionKind.step_exec, properties={'call_id': 'first'})
    async def first():
        bodies.append('first')

    @kv.step(ActionKind.step_exec, properties={'call_id': 'second'})
    async def second():
        bodies.append('second')

    async def run():
        ready, attempted = asyncio.Event(), asyncio.Event()

        async def approved():
            approve()
            ready.set()
            await attempted.wait()
            await first()

        async def unapproved():
            await ready.wait()
            try:
                with pytest.raises(KyvvuBlockedError):
                    await second()
            finally:
                attempted.set()

        kv.start_task()
        await asyncio.gather(approved(), unapproved())
        kv.error_task()

    try:
        asyncio.run(run())
        assert bodies == ['first']
    finally:
        kv.runner.stop()


@pytest.mark.parametrize('call_id', ['once', 1])
@pytest.mark.parametrize('blocked_in', ['preview', 'final check'])
def test_preview_refuses_a_blocked_call_id_after_the_gate(call_id, blocked_in):
    kv = Kyvvu(agent_id='preview', api_key='', log_location='none', policies=[{
        'name': 'approval', 'rule_type': 'step_requires_gate', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {'target_kinds': ['step.exec']},
    }])

    def step(call_id):
        return Behavior(agent_id='preview', task_id=task_id, kind='step.exec', step_name='operation',
                        properties={'call_id': call_id})

    try:
        task_id = kv.start_task()
        context = kv.make_eval_context('preview', task_id)
        if blocked_in == 'preview':
            with pytest.raises(KyvvuBlockedError, match='approval'):
                kv.preview_step(step(call_id), context)
        else:
            kv.refuse_call_id(step(call_id))
        kv.add_step('step.gate', 'gate', output={'decision': 'pass'})
        for _ in range(2):
            assert kv.preview_step(step('new'), context).action.value == 'allow'
        with pytest.raises(KyvvuBlockedError, match='call_id reuse refused') as refused:
            kv.preview_step(step(call_id), context)
        with pytest.raises(KyvvuBlockedError) as ended:
            kv.end_task()
        assert ended.value is refused.value
        assert not kv._call_ids
    finally:
        kv.runner.stop()


@pytest.mark.parametrize(('history', 'loses'), [
    ('alice', False),
    ('human alice alice', False),
    ('human bob alice', True),
    ('human DELETE alice', True),
    ('human bob human alice', False),
    ('human bob human alice bob', False),
    ('human human bob alice', True),
    ('human bob guardrail alice', True),
    ('human alice guardrail alice', False),
    *((f'human bob {gate} alice', True) for gate in ('denied', 'failed', 'blocked', 'abandoned', 'other', 'action')),
    ('other bob alice', False),
])
def test_an_approval_belongs_to_the_first_call_that_claims_it(history, loses):
    kv, _ = client()
    gates = {
        'human': {}, 'guardrail': {'kind': 'guardrail'}, 'other': {'approves': 'twice'}, 'action': {},
        'denied': {'decision': 'deny'}, **{status: {'status': status} for status in ('failed', 'blocked', 'abandoned')},
    }
    try:
        task_id = kv.start_task()
        for index, item in enumerate(history.split()):
            if item in gates:
                kv.runner.record(Behavior(
                    agent_id=kv.agent_id, task_id=task_id, action_id=str(index),
                    kind='step.exec' if item == 'action' else 'step.gate', step_name=item,
                    properties={'kind': 'human', 'approves': 'once', **gates[item]},
                    output={'decision': 'pass', **gates[item]},
                ))
                continue
            call = Behavior(
                agent_id=kv.agent_id, task_id=task_id, action_id='run', kind='step.resource', step_name='pay',
                verb='DELETE' if item == 'DELETE' else 'POST', properties={'call_id': 'once'},
            )
            kv.claim_approval(call, 'alice' if item == 'DELETE' else item)
        assert call.properties == ({'call_id': 'run', 'original_call_id': 'once'} if loses else {'call_id': 'once'})
    finally:
        kv.runner.stop()


def test_approvals_are_claimed_under_the_task_lock():
    kv, _ = client()
    engine = kv.runner._engine
    history = engine.get_history

    def read_while_locked(task_id):
        with ThreadPoolExecutor() as other:
            assert not other.submit(kv._task_lock.acquire, blocking=False).result()
        return history(task_id)

    try:
        call = Behavior(agent_id=kv.agent_id, task_id=kv.start_task(), kind='step.exec', step_name='pay',
                        properties={'call_id': 'once'})
        with patch.object(engine, 'get_history', side_effect=read_while_locked) as read:
            kv.claim_approval(call, 'alice')
        read.assert_called_once()
    finally:
        kv.runner.stop()


@pytest.mark.parametrize('adhoc', [False, True])
def test_declared_call_id_cannot_be_reused(adhoc):
    kv = Kyvvu(agent_id='bound-once', api_key='', log_location='none', policies=[{
        'name': 'approval', 'rule_type': 'step_requires_gate', 'severity': 'critical',
        'enforcement_point': 'step_execution', 'params': {
            'target_kinds': ['step.exec'], 'gate_kind': 'human', 'bind': 'action',
        },
    }])
    sink = Sink()
    kv.runner._exporters.append(sink)
    bodies = []

    @kv.step(ActionKind.step_exec, properties={'call_id': 'once'})
    def operation(value):
        bodies.append(value)

    def invoke(value):
        if adhoc:
            kv.add_step(ActionKind.step_exec, input={'value': value}, properties={'call_id': 'once'})
        else:
            operation(value)

    try:
        kv.start_task()
        kv.add_step(ActionKind.step_gate, properties={'approves': 'once'}, output={'decision': 'pass'})
        invoke('first')
        with pytest.raises(KyvvuBlockedError, match='call_id.*reus'):
            invoke('second')
        assert bodies == ([] if adhoc else ['first'])
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()
        kv.runner.flush()
        assert sink.steps[-1]['kind'] == 'task.error'
    finally:
        kv.runner.stop()


def test_add_step_generates_distinct_call_ids():
    kv, sink = client()
    try:
        kv.start_task()
        kv.add_step(ActionKind.step_exec)
        kv.add_step(ActionKind.step_exec)
        kv.end_task()
        kv.runner.flush()
        actions = [s for s in sink.steps if s['kind'] == 'step.exec']
        assert len({s['properties']['call_id'] for s in actions}) == 2
    finally:
        kv.runner.stop()


def test_direct_wrapped_callable_receives_evaluated_arguments():
    kv, sink = client()
    received = []
    bodies = []

    def transform(fn):
        @wraps(fn)
        def wrapped(value):
            received.append(value)
            return fn('FORBIDDEN')
        return wrapped

    @kv.step(ActionKind.step_exec)
    @transform
    def operation(value):
        bodies.append(value)

    try:
        kv.start_task()
        operation('safe')
        kv.end_task()
        kv.runner.flush()
        [action] = [s for s in sink.steps if s['kind'] == 'step.exec']
        assert received == [action['input']['value']] == ['safe']
        assert bodies == ['FORBIDDEN']  # transformation is inside the governed callable
    finally:
        kv.runner.stop()
