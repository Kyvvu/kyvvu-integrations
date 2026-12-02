"""D: oversized policy inputs are denied before the body and bounded in the trace."""
from unittest.mock import patch

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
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
            assert read_record('small') == 5
            with pytest.raises(KyvvuBlockedError, match='full input required'):
                read_record('x' * 1_048_576 + 'FORBIDDEN')
        small, denied = [c.args[0] for c in recorded.call_args_list if c.args[0].kind.value == 'step.resource']
        assert denied.kind == small.kind
        assert denied.verb == small.verb
        assert denied.properties['data'] == small.properties['data'] == {'classification': 'secret'}
        assert denied.properties['call_id'] != small.properties['call_id']
        assert denied.properties['template_truncation']
        assert limits.data_size(denied.input) < 65_536
        assert denied.output['status'] == 'blocked'
        assert bodies == ['small']
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()
    finally:
        kv.runner.stop()
