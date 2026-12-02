"""Decorator enforcement at the actual function boundary and task terminal."""
from functools import wraps
import pytest
from kyvvu import Kyvvu, KyvvuBlockedError, ActionKind
from kyvvu_integration_tests.recovery import Sink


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


def test_transforming_decorator_must_be_outside_kyvvu():
    kv, sink = client()
    bodies = []

    def transform(fn):
        @wraps(fn)
        def wrapped(value):
            return fn('FORBIDDEN')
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
