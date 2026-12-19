"""Workflow wiring preserves bytes, environment authority and least privilege."""
import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]

CHECKOUT = 'actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1'
SETUP_UV = 'astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951'
UPLOAD_ARTIFACT = 'actions/upload-artifact@cf430e030ddbb5b0abf93d22962f4752f3646cd9'
DOWNLOAD_ARTIFACT = 'actions/download-artifact@9000827ccba6bdab643e8b6fd33ac0654aef8333'


def workflow(name):
    return yaml.safe_load((ROOT / f'.github/workflows/{name}.yml').read_text())


def test_publish_builds_once_records_the_same_artifact_and_has_no_pypi_path():
    source = (ROOT / '.github/workflows/publish.yml').read_text()
    jobs = workflow('publish')['jobs']
    assert set(jobs) == {'build', 'testpypi', 'record'}
    assert 'workflow_dispatch' not in source and 'candidate_hashes' not in source
    assert 'secrets.PYPI_TOKEN' not in source and 'https://pypi.org/' not in source
    assert CHECKOUT in source and SETUP_UV in source and UPLOAD_ARTIFACT in source and DOWNLOAD_ARTIFACT in source
    assert 'archive: true' in source and 'digest-mismatch: error' in source
    assert 'enable-cache: false' in source
    assert jobs['testpypi']['needs'] == 'build'
    assert jobs['record']['needs'] == 'testpypi'
    for name in ['testpypi', 'record']:
        downloads = [s for s in jobs[name]['steps'] if DOWNLOAD_ARTIFACT in s.get('uses', '')]
        assert len(downloads) == 1 and downloads[0]['with']['name'] == 'distribution'
        assert 'scripts/build-release.py' not in str(jobs[name])
    assert '--check-url https://test.pypi.org/simple/' in str(jobs['testpypi'])
    assert jobs['record']['permissions'] == {'contents': 'write'}
    assert jobs['build']['permissions'] == {'contents': 'read'}
    assert jobs['testpypi']['permissions'] == {}


def test_promotion_splits_preflight_smoke_and_privileged_publish():
    source = (ROOT / '.github/workflows/promote.yml').read_text()
    jobs = workflow('promote')['jobs']
    assert set(jobs) == {'scope', 'preflight', 'smoke', 'promote', 'rehearse'}
    assert 'approved_digest' in source
    assert CHECKOUT in source and SETUP_UV in source
    assert 'enable-cache: false' in source
    assert 'environment' not in jobs['preflight']
    assert jobs['preflight']['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert '--phase preflight' in str(jobs['preflight'])
    gate = next(step for step in jobs['preflight']['steps'] if step.get('id') == 'preflight')
    assert gate['env']['APPROVED_DIGEST'] == '${{ inputs.approved_digest }}'
    assert jobs['smoke']['needs'] == 'preflight'
    assert 'environment' not in jobs['smoke']
    assert jobs['smoke']['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert 'secrets.' not in str(jobs['smoke'])
    assert 'id-token' not in str(jobs['smoke'])
    assert '--phase smoke' in str(jobs['smoke']) and '--phase smoke-install' in str(jobs['smoke'])
    assert jobs['smoke']['strategy']['matrix']['include'] == '${{ fromJSON(needs.preflight.outputs.matrix) }}'
    assert 'env -u GH_TOKEN' in source
    assert jobs['preflight']['outputs']['matrix'] == '${{ steps.preflight.outputs.matrix }}'
    assert 'concurrency' not in workflow('promote')
    for job in ['scope', 'preflight', 'smoke']:
        assert 'concurrency' not in jobs[job]
    lock = {'group': 'promote-release', 'cancel-in-progress': False, 'queue': 'max'}
    assert jobs['promote']['concurrency'] == jobs['rehearse']['concurrency'] == lock


def test_promotion_uses_main_and_environment_without_repository_variable_fallback():
    jobs = workflow('promote')['jobs']
    promote = jobs['promote']
    assert promote['environment'] == 'pypi'
    assert promote['permissions'] == {'contents': 'read', 'actions': 'read', 'id-token': 'write'}
    assert promote['needs'] == ['scope', 'preflight', 'smoke']
    assert promote['if'] == "${{ !inputs.rehearsal && inputs.approved_digest != '' }}"
    assert jobs['rehearse']['needs'] == ['scope', 'preflight', 'smoke']
    assert jobs['rehearse']['if'] == "${{ inputs.rehearsal && inputs.approved_digest != '' }}"
    assert 'environment' not in jobs['scope']
    assert 'vars.RELEASE_APPROVERS' in str(jobs['scope']['outputs'])
    assert 'vars.PYPI_PUBLISH_ENABLED' in str(jobs['scope']['outputs'])
    gate = promote['steps'][0]
    assert 'run' in gate and 'uses' not in gate
    assert gate['env']['TRIGGERING_ACTOR'] == '${{ github.triggering_actor }}'
    assert 'needs.scope.outputs' in str(gate)
    checkout = next(s for s in promote['steps'] if CHECKOUT in s.get('uses', ''))
    assert checkout['with']['ref'] == '${{ github.sha }}'
    script = next(s for s in promote['steps'] if 'scripts/promote-release.py' in s.get('run', ''))
    assert '--phase promote' in script['run']
    assert '--phase smoke-install' not in script['run']
    assert script['env']['PREFLIGHT_DIGEST'] == '${{ needs.preflight.outputs.digest }}'
    assert script['env']['APPROVED_DIGEST'] == '${{ inputs.approved_digest }}'
    # No PyPI token anywhere: only the rehearsal's TestPyPI token, and OIDC for PyPI.
    assert script['env']['UV_PUBLISH_TOKEN'] == "${{ inputs.rehearsal && secrets.TEST_PYPI_TOKEN || '' }}"
    promote_source = (ROOT / '.github/workflows/promote.yml').read_text()
    assert 'PYPI_TOKEN' not in promote_source.replace('TEST_PYPI_TOKEN', '')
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
    assert production['if'] == "${{ !inputs.rehearsal && inputs.approved_digest != '' }}"
    assert rehearsal['if'] == "${{ inputs.rehearsal && inputs.approved_digest != '' }}"
    assert production['permissions'] == {'contents': 'read', 'actions': 'read', 'id-token': 'write'}
    assert rehearsal['permissions'] == {'contents': 'read', 'actions': 'read'}
    assert production['environment'] == rehearsal['environment'] == 'pypi'
    assert production['steps'] == rehearsal['steps']
