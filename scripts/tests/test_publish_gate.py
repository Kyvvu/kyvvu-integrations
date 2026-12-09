"""Workflow wiring preserves bytes, environment authority and least privilege."""
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def workflow(name):
    return yaml.safe_load((ROOT / f'.github/workflows/{name}.yml').read_text())


def test_publish_builds_once_records_the_same_artifact_and_has_no_pypi_path():
    source = (ROOT / '.github/workflows/publish.yml').read_text()
    jobs = workflow('publish')['jobs']
    assert set(jobs) == {'build', 'testpypi', 'record'}
    assert 'workflow_dispatch' not in source and 'candidate_hashes' not in source
    assert 'secrets.PYPI_TOKEN' not in source and 'https://pypi.org/' not in source
    assert jobs['testpypi']['needs'] == 'build'
    assert jobs['record']['needs'] == 'testpypi'
    for name in ['testpypi', 'record']:
        downloads = [s for s in jobs[name]['steps'] if 'actions/download-artifact@' in s.get('uses', '')]
        assert len(downloads) == 1 and downloads[0]['with']['name'] == 'distribution'
        assert 'scripts/build-release.py' not in str(jobs[name])
    assert '--check-url https://test.pypi.org/simple/' in str(jobs['testpypi'])
    assert jobs['record']['permissions'] == {'contents': 'write'}
    assert jobs['build']['permissions'] == {'contents': 'read'}
    assert jobs['testpypi']['permissions'] == {}


def test_promotion_uses_main_and_environment_without_repository_variable_fallback():
    jobs = workflow('promote')['jobs']
    promote = jobs['promote']
    assert promote['environment'] == 'pypi'
    assert promote['permissions'] == {'contents': 'read', 'actions': 'read', 'id-token': 'write'}
    assert promote['needs'] == 'scope'
    assert 'environment' not in jobs['scope']
    assert 'vars.RELEASE_APPROVERS' in str(jobs['scope']['outputs'])
    assert 'vars.PYPI_PUBLISH_ENABLED' in str(jobs['scope']['outputs'])
    gate = promote['steps'][0]
    assert 'run' in gate and 'uses' not in gate
    assert gate['env']['TRIGGERING_ACTOR'] == '${{ github.triggering_actor }}'
    assert 'needs.scope.outputs' in str(gate)
    checkout = next(s for s in promote['steps'] if 'actions/checkout@' in s.get('uses', ''))
    assert checkout['with']['ref'] == '${{ github.sha }}'
    script = next(s for s in promote['steps'] if 'scripts/promote-release.py' in s.get('run', ''))
    # No PyPI token anywhere: only the rehearsal's TestPyPI token, and OIDC for PyPI.
    assert script['env']['UV_PUBLISH_TOKEN'] == "${{ inputs.rehearsal && secrets.TEST_PYPI_TOKEN || '' }}"
    assert 'PYPI_TOKEN' not in (ROOT / '.github/workflows/promote.yml').read_text().replace('TEST_PYPI_TOKEN', '')
    assert promote['permissions'] == {'contents': 'read', 'actions': 'read', 'id-token': 'write'}


@pytest.mark.parametrize('ref,actor,enabled,rehearsal,scope,success', [
    ('refs/heads/main', 'vadim', 'true', 'false', 'true', True),
    ('refs/tags/sdk-v2.0.0', 'vadim', 'true', 'false', 'true', False),
    ('refs/heads/main', 'writer', 'true', 'false', 'true', False),
    ('refs/heads/main', 'vadim', '', 'false', 'true', False),
    ('refs/heads/main', 'vadim', '', 'true', 'true', False),
    ('refs/heads/main', 'vadim', 'true', 'true', 'true', True),
    ('refs/heads/main', 'writer', '', 'true', 'true', False),
    ('refs/heads/main', 'vadim', 'true', 'false', 'false', False),
])
def test_first_step_gate_executes_before_checkout(ref, actor, enabled, rehearsal, scope, success):
    gate = workflow('promote')['jobs']['promote']['steps'][0]['run']
    env = {**os.environ, 'GITHUB_REF': ref, 'TRIGGERING_ACTOR': actor, 'RELEASE_APPROVERS': 'vadim MKaptein',
           'PYPI_PUBLISH_ENABLED': enabled, 'REHEARSAL': rehearsal, 'SCOPED_ONLY': scope}
    result = subprocess.run(['bash', '-e', '-c', gate], env=env, capture_output=True, text=True)
    assert (result.returncode == 0) == success, result.stdout + result.stderr


def test_lowest_direct_checks_resolved_environment_without_resync():
    job = workflow('ci')['jobs']['lowest-direct']
    assert job['env']['CREWAI_TESTING'] == 'true'
    steps = str(job['steps'])
    assert 'uv sync --all-packages --all-extras --group lint --resolution lowest-direct' in steps
    assert 'scripts/check-packages.py --no-sync' in steps
    assert 'third-party floors only' in (ROOT / '.github/workflows/ci.yml').read_text()


def test_only_the_production_job_can_mint_a_pypi_identity_token():
    jobs = workflow('promote')['jobs']
    production, rehearsal = jobs['promote'], jobs['rehearse']
    assert production['if'] == '${{ !inputs.rehearsal }}' and rehearsal['if'] == '${{ inputs.rehearsal }}'
    assert production['permissions'] == {'contents': 'read', 'actions': 'read', 'id-token': 'write'}
    assert rehearsal['permissions'] == {'contents': 'read', 'actions': 'read'}
    # Same environment and the very same gate and steps: the rehearsal exercises the production path.
    assert production['environment'] == rehearsal['environment'] == 'pypi'
    assert production['steps'] == rehearsal['steps']
