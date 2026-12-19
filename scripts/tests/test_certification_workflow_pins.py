"""Pinned third-party actions in certification.yml."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_certification_workflow_action_pins():
    workflow = yaml.safe_load((ROOT / '.github/workflows/certification.yml').read_text())
    steps = workflow['jobs']['approval']['steps']
    checkout = next(s for s in steps if 'checkout' in s.get('uses', ''))
    setup_uv = next(s for s in steps if 'setup-uv' in s.get('uses', ''))
    assert checkout['uses'].startswith('actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1')
    assert setup_uv['uses'].startswith('astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951')
    assert setup_uv['with']['version'] == '0.12.5'
    assert setup_uv['with']['enable-cache'] is False
    assert checkout['with']['ref'] == '${{ github.event.pull_request.base.sha }}'
    assert checkout['with']['persist-credentials'] is False
    assert workflow['permissions'] == {'contents': 'read', 'pull-requests': 'read', 'actions': 'read'}
    events = workflow[True]  # PyYAML resolves the Actions "on" key as a boolean.
    assert events['pull_request'] is None
    assert set(events['pull_request_review']['types']) == {'submitted', 'dismissed'}
    assert all('GH_TOKEN' not in step.get('env', {}) for step in steps[:-1])
    assert '--offline' in steps[-1]['run'] and '--no-project' in steps[-1]['run']
    assert 'python -I scripts/check-certification.py --repo "$REPOSITORY" --pr "$PR"' in steps[-1]['run']
    for role in ['head', 'base']:
        event = '${{ github.event.pull_request.' + role + '.sha }}'
        assert steps[-1]['env']['CERTIFICATION_' + role.upper()] == event
