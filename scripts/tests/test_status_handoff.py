"""An integration run may propose generated pages, never executable inputs."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from test_status_automation import ROOT, load_script

PAGE = 'frameworks/kyvvu-decorator/README.md'
META = 'status-metadata.json'
REGRESSIONS = 'status-regressions.json'
REPORTS = ('STATUS.md', 'CONFORMANCE.md')


@pytest.fixture
def pair(tmp_path):
    repo, saved = tmp_path / 'repo', tmp_path / 'saved'
    saved.mkdir()
    package = Path(PAGE).parent
    for name in (*REPORTS, PAGE, package / 'integration.yaml', '.github/CODEOWNERS'):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, repo / name)
        if name in (*REPORTS, PAGE):
            (saved / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, saved / name)
    (saved / META).write_text(json.dumps(dict(schema=1, release_engine='2.0.2',
                                            prerelease_available=False, prerelease_engine=None)))
    (saved / REGRESSIONS).write_text('[]')
    return repo, saved


def stage(repo, saved):
    return subprocess.run([sys.executable, '-I', ROOT / 'scripts/stage-status-proposal.py',
                           '--repo', repo, '--artifact-dir', saved],
                          capture_output=True, text=True, timeout=4)


@pytest.mark.parametrize('case', [
    'missing', 'unknown', 'directory', 'nested', 'badge', 'outside', 'extra', 'hardlink', 'fifo',
    'package-symlink', 'artifact-symlink', 'target-symlink', 'nul', 'binary', 'oversize', 'empty',
    'schema-bool', 'duplicate', 'mismatch', 'version', 'partial', 'no-list', 'untrusted-name',
    'duplicate-name', 'invalid-step',
])
def test_bad_input_never_stages_or_reports(case, pair, tmp_path, monkeypatch):
    repo, saved = pair
    status, page = saved / 'STATUS.md', saved / PAGE
    status.write_text(status.read_text() + 'changed\n')
    before = (repo / 'STATUS.md').read_bytes()
    if case == 'missing':
        page.unlink()
    elif case == 'unknown':
        (saved / 'extra').write_text('stray')
    elif case == 'directory':
        (saved / 'harnesses/unknown').mkdir(parents=True)
    elif case == 'nested':
        (page.parent / 'action.yml').write_text('stray')
    elif case == 'badge':
        page.write_text(page.read_text().replace('verified', 'invalid'))
    elif case == 'outside':
        page.write_text(page.read_text() + 'unrelated prose')
    elif case == 'extra':
        (saved / 'STATUS-PRERELEASE.md').write_text('stray')
    elif case == 'hardlink':
        os.link(page, tmp_path / 'link')
    elif case == 'fifo':
        (saved / REGRESSIONS).unlink()
        os.mkfifo(saved / REGRESSIONS)
    elif case == 'package-symlink':
        shutil.move(repo / 'frameworks', tmp_path / 'outside')
        (repo / 'frameworks').symlink_to(tmp_path / 'outside')
    elif case == 'artifact-symlink':
        shutil.move(saved / 'frameworks', tmp_path / 'outside')
        (saved / 'frameworks').symlink_to(tmp_path / 'outside')
    elif case == 'target-symlink':
        (repo / PAGE).unlink()
        (repo / PAGE).symlink_to(page)
    elif case in ('nul', 'binary', 'oversize', 'empty'):
        status.write_bytes({'nul': b'x\0', 'binary': b'\xff', 'oversize': b'a' * 1048577, 'empty': b''}[case])
    elif case == 'duplicate':
        data = (saved / META).read_text()
        (saved / META).write_text('{"release_engine": "1.1",' + data[1:])
    elif case in ('schema-bool', 'mismatch', 'version', 'partial'):
        metadata = json.loads((saved / META).read_text())
        metadata.update({'schema-bool': dict(schema=True), 'mismatch': dict(prerelease_engine='9'),
                         'version': dict(release_engine='@someone'), 'partial': dict(
                             prerelease_available=True, prerelease_engine='3.0.0rc1')}[case])
        (saved / META).write_text(json.dumps(metadata))
    else:
        entry = ['decorator', 'step 4: failed']
        (saved / REGRESSIONS).write_text(json.dumps({
            'no-list': {}, 'untrusted-name': [['other', entry[1]]],
            'duplicate-name': [entry, entry], 'invalid-step': [['decorator', 'not an error']],
        }[case]))
    assert stage(repo, saved).returncode
    assert (repo / 'STATUS.md').read_bytes() == before
    reporter = load_script()
    monkeypatch.setattr(reporter, 'gh', lambda *_: pytest.fail('unexpected GitHub call'))
    with pytest.raises((ValueError, OSError)):
        reporter.publish_from_artifact(repo, saved, 'example/project')



def test_unchanged_and_prerelease_runs_propose_only_changed_pages(pair, monkeypatch):
    repo, saved = pair
    unchanged = stage(repo, saved)
    assert unchanged.returncode == 0, unchanged.stderr
    assert unchanged.stdout.splitlines() == ['list<<END_PATHS', 'END_PATHS']
    metadata = json.loads((saved / META).read_text())
    metadata.update(prerelease_available=True, prerelease_engine='3.0.0rc1')
    (saved / META).write_text(json.dumps(metadata))
    for report in REPORTS:
        shutil.copyfile(saved / report, saved / report.replace('.md', '-PRERELEASE.md'))
    (saved / PAGE).write_text((saved / PAGE).read_text().replace('Status: **verified**', 'Status: **contributed**'))
    (saved / 'STATUS.md').write_text((saved / 'STATUS.md').read_text() + 'changed\n')
    (saved / 'prerelease-regressions.json').write_text(json.dumps([['decorator', 'step 4: failed\n@someone']]))
    issues = []
    reporter = load_script()

    def fake_gh(*args):
        if args[:2] == ('issue', 'list'):
            return issues
        assert args[:2] == ('issue', 'create')
        issues.append({'body': Path(args[args.index('--body-file') + 1]).read_text()})

    monkeypatch.setattr(reporter, 'gh', fake_gh)
    for _ in range(2):
        reporter.publish_from_artifact(repo, saved, 'example/project')
    assert len(issues) == 1
    assert '3.0.0rc1' in issues[0]['body'] and '@someone' not in issues[0]['body']
    assert '@vadim-kyvvu' in issues[0]['body']
    result = stage(repo, saved)
    assert result.returncode == 0, result.stderr
    changed = {'STATUS.md', 'STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md', PAGE}
    assert result.stdout.splitlines() == ['list<<END_PATHS', *sorted(changed), 'END_PATHS']
    assert all((repo / name).read_bytes() == (saved / name).read_bytes() for name in changed)
    assert not (repo / META).exists()


def test_checkout_and_archive_cannot_overlap(pair):
    repo, saved = pair
    inside = repo / 'saved'
    shutil.move(saved, inside)
    assert stage(repo, inside).returncode


@pytest.mark.parametrize('path,old,new', [(PAGE, 'Status: **verified**', 'Status: **certified**'),
                                          ('STATUS.md', '| verified |', '| certified |')])
def test_reports_cannot_claim_certification_for_noncertified_packages(pair, path, old, new):
    repo, saved = pair
    (saved / path).write_text((saved / path).read_text().replace(old, new))
    assert stage(repo, saved).returncode


def test_privileged_steps_consume_the_generation_jobs_exact_artifact(tmp_path):
    import re
    workflows = ROOT / '.github/workflows'
    for name in ('ci', 'certification-live', 'status'):
        source = (workflows / f'{name}.yml').read_text()
        assert 'PLATFORM_READ_KEY' not in source and 'GIT_ASKPASS' not in source
        for job in yaml.safe_load(source)['jobs'].values():
            for step in job['steps']:
                if 'uses' in step:
                    assert re.fullmatch(r'[\w./-]+@[0-9a-f]{40}', step['uses'])
    jobs = yaml.safe_load((workflows / 'status.yml').read_text())['jobs']
    assert set(jobs) == {'status', 'report-regressions', 'propose'}
    generate = jobs['status']
    assert generate['permissions'] == {'contents': 'read'}
    assert 'secrets.' not in str(generate)
    steps = generate['steps']
    compute = next(step['run'] for step in steps if step.get('name') == 'Compute statuses')
    assert '-m kyvvu_integration_tests.status' in compute and '--candidate' not in compute
    candidate = next(step['run'] for step in steps if step.get('name') == 'Compute prerelease status')
    assert '--candidate' in candidate and '--no-update-pages' in candidate
    assert '--output STATUS-PRERELEASE.md' in candidate
    upload = steps[-1]
    assert upload['uses'].startswith('actions/upload-artifact@')
    assert upload['with']['archive'] and upload['with']['if-no-files-found'] == 'error'
    assert upload['with']['name'] == 'integration-status-${{ github.run_attempt }}'
    assert {META, REGRESSIONS, *REPORTS, 'prerelease-regressions.json', 'STATUS-PRERELEASE.md',
            'CONFORMANCE-PRERELEASE.md', 'frameworks/*/README.md', 'frameworks/*/docs/index.md',
            'harnesses/*/README.md', 'harnesses/*/docs/index.md'} == set(upload['with']['path'].splitlines())
    assert generate['outputs']['artifact-id'] == '${{ steps.' + upload['id'] + '.outputs.artifact-id }}'
    for name, permissions in [('report-regressions', {'issues': 'write'}), ('propose', {})]:
        job = jobs[name]
        assert job['if'] == ("(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch') "
                              "&& github.ref == 'refs/heads/main'")
        assert job['permissions'] == {'contents': 'read', **permissions}
        assert job['needs'] == 'status'
        steps = job['steps']
        assert steps[0]['with'] == {'ref': 'refs/heads/main', 'persist-credentials': False}
        assert not any('sync --' in s.get('run', '') for s in steps)
        download = next(s for s in steps if s.get('uses', '').startswith('actions/download-artifact@'))
        verify = next(s for s in steps if 'STATUS_ARTIFACT_ID' in s.get('env', {}))
        assert steps.index(verify) < steps.index(download)
        artifact_id = '${{ needs.status.outputs.artifact-id }}'
        assert verify['env']['STATUS_ARTIFACT_ID'] == artifact_id
        for value in ('', '0', '-1', '03', '1,2', '1\n2', '17'):
            result = subprocess.run(['bash', '-ec', verify['run']], cwd=tmp_path, capture_output=True,
                                    env={'STATUS_ARTIFACT_ID': value})
            assert (result.returncode == 0) == (value == '17')
        assert download['with'] == {'artifact-ids': artifact_id, 'merge-multiple': True, 'digest-mismatch': 'error',
                                    'path': '${{ runner.temp }}/integration-status'}
        guard = next(s for s in steps if 'git rev-parse HEAD' in s.get('run', ''))
        assert steps.index(guard) < steps.index(download)
        git = tmp_path / 'git'
        git.write_text('#!/bin/sh\necho ' + 'a' * 40 + '\n')
        git.chmod(0o755)
        for sha in ('a' * 40, 'b' * 40):
            result = subprocess.run(['/bin/bash', '-ec', guard['run']], capture_output=True,
                                    env={'PATH': str(tmp_path), 'GITHUB_SHA': sha})
            assert (result.returncode == 0) == sha.startswith('a')
    issues = jobs['report-regressions']['steps']
    assert 'secrets.' not in str(issues)
    assert 'GH_TOKEN' not in str(issues[:-1])
    assert 'status-issues.py' in issues[-1]['run'] and 'uv run' not in issues[-1]['run']
    paths, app, proposal = jobs['propose']['steps'][-3:]
    assert 'stage-status-proposal.py' in paths['run'] and 'GITHUB_OUTPUT' in paths['run']
    assert app['uses'].startswith('actions/create-github-app-token@')
    assert app['if'] == proposal['if'] == "steps.paths.outputs.list != ''"
    assert app['with']['repositories'] == '${{ github.event.repository.name }}'
    assert {key: value for key, value in app['with'].items() if key.startswith('permission-')} == {
        'permission-contents': 'write', 'permission-pull-requests': 'write'}
    assert proposal['uses'].startswith('peter-evans/create-pull-request@')
    assert proposal['with']['token'] == '${{ steps.app.outputs.token }}'
    assert proposal['with']['add-paths'] == '${{ steps.paths.outputs.list }}'
    assert proposal['with']['base'] == 'main'


def test_issue_cli_can_read_saved_and_standalone_regressions(pair, tmp_path):
    repo, saved = pair
    gh = tmp_path / 'gh'
    gh.write_text("""#!/bin/sh
set -eu
case "$2" in
  list) echo '[]';;
  create)
    while [ "$1" != --body-file ]; do shift; done
    /bin/cat "$2" >> "$REPORT"
    ;;
  *) exit 2 ;;
esac
""")
    gh.chmod(0o755)
    report = tmp_path / 'created'
    cli = [sys.executable, '-I', ROOT / 'scripts/status-issues.py', '--root', repo]

    def run(*args, repository='example/project'):
        env = {**os.environ, 'PATH': str(tmp_path), 'REPORT': str(report)}
        return subprocess.run([*cli, '--repo', repository, *args], env=env,
                              text=True, capture_output=True, timeout=5)

    (saved / REGRESSIONS).write_text(json.dumps([['decorator', 'step 17: event oversized']]))
    assert 'required' in run().stderr
    assert run(saved / REGRESSIONS).returncode == 2
    assert run('--artifact-dir', saved, '--engine', '2').returncode == 2
    assert run('--artifact-dir', saved, repository='../project').returncode
    assert not report.exists()
    assert run('--artifact-dir', saved).returncode == 0
    assert run(saved / REGRESSIONS, '--engine', '2.0.3rc1').returncode == 0
    body = report.read_text()
    assert body.count('step 17: event oversized') == 2 and '2.0.2' in body and '2.0.3rc1' in body
    gh.write_text('#!/bin/sh\nif [ "$2" = list ]; then echo "[]"; else exit 1; fi\n')
    assert run('--artifact-dir', saved).returncode


@pytest.mark.parametrize('script,args', [('status-issues.py', ['--engine', '2', 'regressions.json']),
                                         ('stage-status-proposal.py', [])])
def test_missing_cli_inputs_are_usage_errors(script, args):
    result = subprocess.run([sys.executable, '-I', ROOT / 'scripts' / script, *args], capture_output=True)
    assert result.returncode == 2 and b'required' in result.stderr


def test_last_matching_directory_owner_wins(pair):
    repo, _ = pair
    (repo / '.github/CODEOWNERS').write_text('* @default\n/frameworks/ @team\n/harnesses/ @other\n')
    assert load_script().owners(repo, (repo / PAGE).parent) == '@team'


def test_applied_certification_requires_an_existing_package_and_marker(pair):
    repo, saved = pair
    package = Path(PAGE).parent
    manifest = repo / package / 'integration.yaml'
    manifest.write_text(manifest.read_text().replace('certified: false', 'certified: true'))
    (saved / PAGE).write_text((saved / PAGE).read_text().replace('Status: **verified**', 'Status: **certified**'))
    (saved / 'STATUS.md').write_text((saved / 'STATUS.md').read_text().replace(
        '| Decorator (`decorator`) | framework | verified |', '| Decorator (`decorator`) | framework | certified |'))
    (repo / 'frameworks/other').mkdir()
    assert stage(repo, saved).returncode == 0
    assert 'Status: **certified**' in (repo / PAGE).read_text()
    shutil.copyfile(manifest, repo / 'frameworks/other/integration.yaml')
    assert stage(repo, saved).returncode


@pytest.mark.parametrize('bad', ['symlink', 'package', 'docs', 'row', 'format', 'manifest'])
def test_reject_unsafe_paths_and_reports(pair, tmp_path, bad):
    repo, saved = pair
    if bad == 'symlink':
        (tmp_path / 'alias').symlink_to(saved)
        saved = tmp_path / 'alias'
    elif bad == 'package':
        (repo / 'frameworks/alias').symlink_to(tmp_path)
    elif bad == 'docs':
        (repo / PAGE).with_name('docs').symlink_to(tmp_path)
    elif bad == 'row':
        (saved / REGRESSIONS).write_text('[["decorator"]]')
    elif bad == 'manifest':
        (repo / PAGE).with_name('integration.yaml').write_text('name: "@invalid"')
    else:
        (saved / 'CONFORMANCE.md').write_text('# Unexpected')
    assert stage(repo, saved).returncode


def test_oversized_input_is_rejected_even_when_descriptor_grows(tmp_path, monkeypatch):
    from types import SimpleNamespace
    artifact = load_script().artifact
    entry = tmp_path / 'entry'
    for text in ('abcd', 'abcde', 'a\0', ' '):
        entry.write_text(text)
        if text == 'abcd':
            assert artifact.read(entry, 4) == text
        else:
            with pytest.raises(ValueError):
                artifact.read(entry, 4)
    info = entry.stat()
    entry.write_text('abcde')
    with monkeypatch.context() as context:
        context.setattr(os, 'fstat', lambda _: SimpleNamespace(st_mode=info.st_mode, st_nlink=1, st_size=4))
        with pytest.raises(ValueError):
            artifact.read(entry, 4)


@pytest.mark.parametrize('bad', [
    {'schema': 2}, {'extra': 1}, {'prerelease_available': 0}, {'release_engine': '5' * 65},
])
def test_exact_metadata_types_and_engine_length(pair, bad):
    repo, saved = pair
    metadata = json.loads((saved / META).read_text())
    metadata['release_engine'] = '5' * 64
    (saved / META).write_text(json.dumps(metadata))
    assert stage(repo, saved).returncode == 0
    (saved / META).write_text(json.dumps(metadata | bad))
    assert stage(repo, saved).returncode


def test_regression_diagnostics_are_bounded(pair):
    repo, saved = pair
    limit = 'step 1: failure'.ljust(32000)
    for entry in [['decorator', limit], ['decorator', limit + '!'], {'decorator': 1, 'step 1: failed': 2}]:
        (saved / REGRESSIONS).write_text(json.dumps([entry]))
        valid = entry == ['decorator', limit]
        if valid:
            load_script().artifact.load(repo, saved)
        else:
            with pytest.raises(ValueError):
                load_script().artifact.load(repo, saved)


def test_manifest_can_never_add_output_syntax(pair):
    repo, _ = pair
    folder = (repo / PAGE).parent
    data = folder / 'integration.yaml'
    original = data.read_text()
    data.write_text(original.replace('name: decorator', 'name: "@invalid"'))
    with pytest.raises(ValueError):
        load_script().artifact.packages(repo)
    data.write_text(original)
    folder.rename(folder.with_name('unknown\nname'))
    with pytest.raises(ValueError):
        load_script().artifact.packages(repo)
