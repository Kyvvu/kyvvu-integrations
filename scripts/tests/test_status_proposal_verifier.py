"""Run the workflow's proposal steps in a local repository, including Git errors."""
import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / '.github/workflows/status.yml'
JOBS = yaml.safe_load(WORKFLOW.read_text())['jobs']
TREE = next(step['run'] for step in JOBS['propose']['steps'] if step.get('id') == 'expected-tree')
RECORD = JOBS['status-proposal']['steps'][0]['run']
PAGE = 'frameworks/kyvvu-decorator/README.md'


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')

    def git(*args):
        return subprocess.check_output(['git', *args], text=True, timeout=5).strip()

    git('init', '-q')
    for path in ('STATUS.md', PAGE, 'other.md'):
        Path(path).parent.mkdir(exist_ok=True, parents=True)
        Path(path).write_text('base\n')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'base')
    monkeypatch.setenv('RUNNER_TEMP', str(tmp_path))
    monkeypatch.setenv('GITHUB_OUTPUT', 'output')
    monkeypatch.setenv('GITHUB_SHA', git('rev-parse', 'HEAD'))
    return git


def run(script, **env):
    return subprocess.run(['bash', '-ec', script], env={**os.environ, **env}, timeout=5).returncode


@pytest.mark.parametrize('pages', [('STATUS.md',), ('STATUS.md', PAGE, 'STATUS-PRERELEASE.md')])
def test_tree_contains_only_validated_changes(checkout, pages):
    git = checkout
    Path('other.md').write_text('staged')
    git('add', 'other.md')
    Path('other.md').write_text('unstaged')
    for path in pages:
        Path(path).write_text(f'generated {path}\n')
    index = git('write-tree')
    assert run(TREE, PROPOSAL_PATHS='\n'.join(pages)) == 0
    key, tree = Path('output').read_text().strip().split('=')
    assert key == 'tree' and git('write-tree') == index
    assert sorted(git('diff', '--name-only', 'HEAD', tree).splitlines()) == sorted(pages)
    for path in pages:
        assert git('show', f'{tree}:{path}') == f'generated {path}'


@pytest.mark.parametrize('failure', ['missing', 'symlink', 'empty', 'wrong-base', 'write-tree'])
def test_incomplete_tree_stops_before_token(checkout, failure, tmp_path):
    env = {'PROPOSAL_PATHS': 'STATUS.md'}
    if failure == 'write-tree':
        stub = tmp_path / 'git'
        stub.write_text(f'#!/bin/bash\nif [[ "$1" == write-tree ]]; then exit 75; fi\nexec "{shutil.which("git")}" "$@"\n')
        stub.chmod(0o755)
        env['PATH'] = f'{tmp_path}:{os.environ["PATH"]}'
    elif failure == 'wrong-base':
        env['GITHUB_SHA'] = 'HEAD'
    elif failure == 'empty':
        env['PROPOSAL_PATHS'] = ''
    else:
        Path('STATUS.md').unlink()
        if failure == 'symlink':
            Path('STATUS.md').symlink_to('other.md')
    assert run(TREE, **env) != 0
    assert not Path('output').exists()


@pytest.mark.parametrize(('field', 'value'), [
    ('PR_NUMBER', '0'), ('PR_NUMBER', '01'), ('PR_NUMBER', '12x'), ('PR_NUMBER', '15\n2'),
    ('PR_HEAD', 'a' * 39), ('PR_HEAD', 'A' * 40), ('PR_HEAD', 'a' * 40 + '\n'),
    ('EXPECTED_TREE', 'f' * 41), ('EXPECTED_TREE', ''), ('EXPECTED_TREE', 'G' * 40),
])
def test_only_canonical_records_succeed(field, value):
    values = {'PR_NUMBER': '74', 'PR_HEAD': 'a' * 40, 'EXPECTED_TREE': 'b' * 40}
    assert run(RECORD, **values) == 0
    values[field] = value
    assert run(RECORD, **values) != 0
