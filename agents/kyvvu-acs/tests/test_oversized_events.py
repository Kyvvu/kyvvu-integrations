"""D: oversized ACS wire events retain meaning through the real Guardian."""
from tests._support import GuardianHooks


def test_oversized_event_keeps_kind(tmp_path):
    policy = tmp_path / 'policy.yaml'
    policy.write_text('name: oversized\npolicies: []\n')
    hooks = GuardianHooks(policy, tmp_path / 'logs', trace_path=tmp_path / 'trace.jsonl')
    with hooks.client:
        for value, expected in [('small', 'allow'), ('x' * 1_048_576 + 'FORBIDDEN', 'deny')]:
            decision = hooks.post('steps/toolCallRequest', {
                'tool': {'name': 'read_file'},
                'arguments': {'path': {'value': str(tmp_path / 'local')}, 'text': {'value': value}},
            })
            assert decision['decision'] == expected
        steps = hooks.trace()
    [small] = [s for s in steps if s['kind'] == 'step.resource']
    assert 'template_truncation' not in small['properties']
