"""D: oversized ACS wire events retain meaning through the real Guardian."""
from kyvvu_templates import limits

from tests._support import GuardianHooks


def test_oversized_event_keeps_kind(tmp_path):
    policy = tmp_path / 'policy.yaml'
    policy.write_text('name: oversized\npolicies: []\n')
    hooks = GuardianHooks(policy, tmp_path / 'logs', trace_path=tmp_path / 'trace.jsonl')
    with hooks.client:
        for value in ('small', 'x' * 1_048_576):
            decision = hooks.post('steps/toolCallRequest', {
                'tool': {'name': 'read_file'},
                'arguments': {'path': {'value': str(tmp_path / 'local')}, 'text': {'value': value}},
            })
            assert decision['decision'] == 'allow'
        steps = hooks.trace()
    small, large = [s for s in steps if s['kind'] == 'step.resource']
    assert large['kind'] == small['kind']
    assert large.get('verb') == small.get('verb')
    assert large['properties'].get('data') == small['properties'].get('data')
    assert large['properties'].get('target') == small['properties'].get('target')
    assert 'template_truncation' not in small['properties']
    assert large['properties']['template_truncation']
    assert limits.data_size(large['input']) < 65_536
