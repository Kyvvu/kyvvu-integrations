"""Pull requests get one full check. Each release commit needs its own push run."""
import json
import os
import subprocess
import tomllib
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
CI = yaml.safe_load((ROOT / '.github/workflows/ci.yml').read_text())
JOBS = CI['jobs']


def test_prs_run_once_and_every_main_commit_keeps_its_release_evidence():
    # PyYAML reads the unquoted Actions key "on" as True.
    assert CI[True] == {'pull_request': None, 'push': {'branches': ['main']}}
    concurrency = CI['concurrency']
    assert 'github.event.pull_request.number || github.run_id' in concurrency['group']
    assert concurrency['cancel-in-progress'] == "${{ github.event_name == 'pull_request' }}"


def test_matrix_covers_every_distribution_on_each_supported_python(tmp_path):
    discover = JOBS['discover']
    output = tmp_path / 'output'
    step = next(step for step in discover['steps'] if step.get('id') == 'members')
    subprocess.run(['bash', '-ec', step['run']], cwd=ROOT, check=True, env={**os.environ, 'GITHUB_OUTPUT': str(output)})
    name, value = output.read_text().strip().split('=', 1)
    assert name == 'packages' and discover['outputs'][name] == '${{ steps.members.outputs.packages }}'
    expected = sorted(tomllib.loads(p.read_text())['project']['name'] for p in ROOT.glob('*/*/pyproject.toml'))
    assert sorted(json.loads(value)) == expected

    for job in ('packages', 'lowest-direct'):
        strategy = JOBS[job]['strategy']
        assert not strategy['fail-fast']
        assert strategy['matrix']['package'] == '${{ fromJSON(needs.discover.outputs.packages) }}'
        assert JOBS[job]['env']['PACKAGE'] == '${{ matrix.package }}'
        assert '--package "$PACKAGE"' in '\n'.join(step.get('run', '') for step in JOBS[job]['steps'])
    matrix = JOBS['packages']['strategy']['matrix']
    assert sorted(matrix['python']) == ['3.11', '3.12', (ROOT / '.python-version').read_text().strip(), '3.14']
    assert matrix['exclude'] == [{'python': '3.14', 'package': 'kyvvu-crewai'}]
    assert JOBS['packages']['env']['UV_PYTHON'] == '${{ matrix.python }}'


def test_repository_tests_run_once_per_dependency_set():
    for job in ('repository', 'lowest-direct'):
        steps = JOBS[job]['steps']
        scripts, = [step for step in steps if 'pytest scripts/tests/' in step.get('run', '')]
        assert '-n auto --dist worksteal' in scripts['run']
        if job == 'lowest-direct':
            assert JOBS[job]['strategy']['matrix']['include'] == [{'package': '@scripts'}]
            assert scripts['if'] == "matrix.package == '@scripts'"
            packages, = [step for step in steps if 'scripts/check-packages.py' in step.get('run', '')]
            assert packages['if'] == "matrix.package != '@scripts'"
        else:
            assert 'if' not in scripts and 'strategy' not in JOBS[job]
            assert 'scripts/check-packages.py' not in str(steps)


@pytest.mark.parametrize('outcome', ['success', 'failure', 'cancelled', 'skipped'])
def test_required_check_rejects_any_unsuccessful_job(outcome):
    gate = JOBS['checks']
    assert set(gate['needs']) == set(JOBS) - {'checks'}
    assert gate['if'] == 'always()'
    step, = gate['steps']
    assert step['env']['RESULTS'] == "${{ join(needs.*.result, ' ') }}"
    check = subprocess.run(['bash', '-ec', step['run']], env={'RESULTS': f'success {outcome} success'})
    assert (check.returncode == 0) == (outcome == 'success')
