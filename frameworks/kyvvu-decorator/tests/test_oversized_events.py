"""D: decorator body receives full input while its recorded copy is bounded."""
from unittest.mock import patch

from kyvvu import Kyvvu
from kyvvu_templates import limits


def test_oversized_event_keeps_kind():
    kv = Kyvvu(agent_id='oversized', api_key='', policies=[], log_location='none')
    bodies = []

    @kv.step(kind='step.resource', verb='GET', properties={'data': {'classification': 'secret'}})
    def read_record(value):
        bodies.append(value)
        return len(value)

    try:
        kv.start_task()
        with patch.object(kv.runner, 'record', wraps=kv.runner.record) as recorded:
            for value in ('small', 'x' * 1_048_576):
                assert read_record(value) == len(value)
        small, large = [c.args[0] for c in recorded.call_args_list if c.args[0].kind.value == 'step.resource']
        assert large.kind == small.kind
        assert large.verb == small.verb
        assert large.properties['data'] == small.properties['data'] == {'classification': 'secret'}
        assert large.properties['call_id'] != small.properties['call_id']
        assert 'template_truncation' not in small.properties
        assert large.properties['template_truncation']
        assert limits.data_size(large.input) < 65_536
        assert bodies == ['small', 'x' * 1_048_576]
        kv.end_task()
    finally:
        kv.runner.stop()
