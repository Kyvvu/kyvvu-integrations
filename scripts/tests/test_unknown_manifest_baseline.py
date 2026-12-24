"""Every bundled/example manifest warns on unknown steps without blocking them."""
from pathlib import Path

import pytest
from kyvvu_engine import Behavior, EvalContext, KyvvuRunner, load_manifest_policies

ROOT = Path(__file__).resolve().parents[2]
MANIFESTS = sorted([*ROOT.glob('frameworks/*/kyvvu*/manifests/*.yaml'), *ROOT.glob('harnesses/*/kyvvu*/manifests/*.yaml'),
                    *ROOT.glob('utilities/skeletons/*/*/manifests/*.yaml')])


@pytest.mark.parametrize('manifest', MANIFESTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_unknown_step_warns_without_blocking(manifest):
    policies = load_manifest_policies(str(manifest))
    baseline = [p for p in policies if p['name'] == 'Warn on unclassified steps']
    assert len(baseline) == 1
    runner = KyvvuRunner(policies=baseline, api_key='', log_location='none', sweep_enabled=False)
    context = EvalContext(agent_id='agent', task_id='task')
    try:
        runner.record(Behavior(agent_id='agent', task_id='task', action_id='start', kind='task.start', step_name='start'))
        for index, (kind, expected) in enumerate([('step.unknown', 'warn'), ('step.exec', 'allow')]):
            result = runner.evaluate(Behavior(agent_id='agent', task_id='task', action_id=f'step-{index}',
                                              kind=kind, step_name='local'), context)
            assert result.action.value == expected
    finally:
        runner.stop()
