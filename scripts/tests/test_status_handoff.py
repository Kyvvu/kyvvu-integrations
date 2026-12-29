"""An integration run may propose generated pages, never executable inputs."""
import json
import os
from datetime import date
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from test_status_automation import ROOT, load_script

PAGE = 'frameworks/kyvvu-decorator/README.md'
EVIDENCE = 'status-evidence.json'
CANDIDATE_EVIDENCE = 'status-prerelease-evidence.json'
REGRESSIONS = 'status-regressions.json'
REPORTS = ('STATUS.md', 'CONFORMANCE.md')


def _import_status():
    sys.path.insert(0, str(ROOT / 'utilities/integration-tests'))
    from kyvvu_integration_tests.status import Result, render, render_conformance, write_evidence
    return Result, render, render_conformance, write_evidence


def decorator_result(engine='2.0.2', *, certified=False, steps=None, conformance=None):
    Result, *_ = _import_status()
    complete = {step: [] for step in (*range(1, 12), 14, 15, 16, 17)}
    if steps:
        complete.update(steps)
    return Result('decorator', 'framework', certified, engine, complete, conformance or {}, display_name='Decorator')


def write_valid_artifact(saved, *, checked=None, result=None, candidate=False, candidate_result=None):
    Result, render, render_conformance, write_evidence = _import_status()
    result = result or decorator_result()
    checked = checked or date(2026, 12, 16)
    (saved / 'STATUS.md').write_text(render([result], checked))
    (saved / 'CONFORMANCE.md').write_text(render_conformance([result]))
    write_evidence(saved / EVIDENCE, [result], checked)
    (saved / REGRESSIONS).write_text('[]\n')
    if candidate:
        candidate_result = candidate_result or decorator_result('3.0.0rc1', steps={4: ['blocked']})
        (saved / 'STATUS-PRERELEASE.md').write_text(render([candidate_result], checked))
        (saved / 'CONFORMANCE-PRERELEASE.md').write_text(render_conformance([candidate_result]))
        write_evidence(saved / CANDIDATE_EVIDENCE, [candidate_result], checked)
        (saved / 'prerelease-regressions.json').write_text(
            json.dumps([['decorator', 'step 4: blocked']]) + '\n')


@pytest.fixture
def pair(tmp_path):
    repo, saved = tmp_path / 'repo', tmp_path / 'saved'
    saved.mkdir()
    package = Path(PAGE).parent
    for name in (PAGE, package / 'integration.yaml', '.github/CODEOWNERS'):
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, repo / name)
    (saved / PAGE).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(ROOT / PAGE, saved / PAGE)
    write_valid_artifact(saved)
    for name in (*REPORTS, PAGE):
        shutil.copyfile(saved / name, repo / name)
    return repo, saved


def stage(repo, saved):
    return subprocess.run([sys.executable, '-I', ROOT / 'scripts/stage-status-proposal.py',
                           '--repo', repo, '--artifact-dir', saved],
                          capture_output=True, text=True, timeout=4)


def fail_step(saved, step, message, engine='2.0.2'):
    result = decorator_result(engine, steps={step: [message]})
    write_valid_artifact(saved, result=result)
    page = saved / PAGE
    page.write_text(page.read_text().replace('Status: **verified**', 'Status: **contributed**'))
    (saved / REGRESSIONS).write_text(json.dumps([['decorator', f'step {step}: {message}']]))


@pytest.mark.parametrize('bad', [
    'invented', 'suppressed', 'old-badge', 'case-injection', 'image', 'step-alias', 'compact-date',
    'untrusted-link', 'case-control', 'check-claim', 'step-control', 'entity', 'traversal',
])
def test_consistent_looking_but_fabricated_evidence_stops_both_consumers(pair, monkeypatch, bad):
    repo, saved = pair
    if bad == 'invented':
        (saved / REGRESSIONS).write_text('[["decorator", "step 5: fabricated"]]')
    elif bad in {'old-badge', 'suppressed'}:
        fail_step(saved, 4, 'blocked')
        if bad == 'old-badge':
            shutil.copyfile(repo / PAGE, saved / PAGE)
        else:
            (saved / REGRESSIONS).write_text('[]')
    elif bad in {'step-alias', 'compact-date'}:
        text = (saved / EVIDENCE).read_text()
        (saved / EVIDENCE).write_text(text.replace('"1":', '"01":') if bad == 'step-alias'
                                      else text.replace('2026-12-16', '20261216'))
    elif bad == 'step-control':
        fail_step(saved, 4, 'blocked\r## status')
    else:
        key, value = {
            'case-injection': ('suite/file.yaml\n## certified', 'passed'),
            'traversal': ('../file.yaml', 'passed'),
            'image': ('suite/file.yaml', 'not applicable: ![alt](url)'),
            'untrusted-link': ('suite/file.yaml', 'not applicable: [see test](//example.org)'),
            'case-control': ('suite/file.yaml', 'failed\r## more'),
            'check-claim': ('suite/file.yaml', 'not applicable: **certified**'),
            'entity': ('suite/file.yaml', 'not applicable: &#64;user'),
        }[bad]
        write_valid_artifact(saved, result=decorator_result(conformance={key: value}))
    reporter = load_script()
    monkeypatch.setattr(reporter, 'gh', lambda *_: pytest.fail('unexpected GitHub call'))
    with pytest.raises(ValueError):
        reporter.publish_from_artifact(repo, saved, 'example/project')
    assert stage(repo, saved).returncode


def test_trusted_checkout_order_matches_the_status_generator(pair):
    repo, saved = pair
    acs = repo / 'harnesses/kyvvu-acs'
    acs.mkdir(parents=True)
    shutil.copyfile(ROOT / 'harnesses/kyvvu-acs/integration.yaml', acs / 'integration.yaml')
    Result, render, render_conformance, write_evidence = _import_status()
    results = [decorator_result(), Result('acs', 'harness', False, '2.0.3',
                                          {n: [] for n in range(1, 18)},
                                          display_name='OWASP Agent Control Standard')]
    checked = date(2026, 12, 19)
    write_evidence(saved / EVIDENCE, results, checked)
    (saved / 'STATUS.md').write_text(render(results, checked))
    (saved / 'CONFORMANCE.md').write_text(render_conformance(results))
    applied = stage(repo, saved)
    assert applied.returncode == 0, applied.stderr
    assert (repo / 'STATUS.md').read_bytes() == (saved / 'STATUS.md').read_bytes()


@pytest.mark.parametrize('case', [
    'missing', 'unknown', 'directory', 'nested', 'badge', 'outside', 'extra', 'hardlink', 'fifo',
    'package-symlink', 'artifact-symlink', 'target-symlink', 'nul', 'binary', 'oversize', 'empty',
    'schema-bool', 'duplicate', 'engine', 'partial', 'no-list', 'untrusted-name',
    'duplicate-name', 'invalid-step', 'prose-cert', 'table-row', 'arbitrary-status', 'bad-diagnostic',
    'conformance-case', 'swapped-candidate',
])
def test_bad_input_never_stages_or_reports(case, pair, tmp_path, monkeypatch):
    repo, saved = pair
    status, page = saved / 'STATUS.md', saved / PAGE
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
        payload = json.loads((saved / EVIDENCE).read_text())
        payload['integrations'].append(payload['integrations'][0])
        (saved / EVIDENCE).write_text(json.dumps(payload))
    elif case in ('schema-bool', 'engine', 'partial'):
        payload = json.loads((saved / EVIDENCE).read_text())
        if case == 'schema-bool':
            payload['schema'] = True
        elif case == 'engine':
            payload['integrations'][0]['engine'] = '@someone'
        else:
            write_valid_artifact(saved, candidate=True)
            (saved / 'STATUS-PRERELEASE.md').unlink()
        (saved / EVIDENCE).write_text(json.dumps(payload))
    elif case == 'prose-cert':
        status.write_text(status.read_text() + '\nDecorator (`decorator`) is **certified**\n')
    elif case == 'table-row':
        status.write_text(status.read_text().replace(
            '| Decorator (`decorator`) | framework | verified |',
            'Decorator (`decorator`) | framework | **certified** |', 1))
    elif case == 'arbitrary-status':
        status.write_text(status.read_text().replace('| verified |', '| invalid |'))
    elif case == 'bad-diagnostic':
        payload = json.loads((saved / EVIDENCE).read_text())
        payload['integrations'][0]['steps']['4'] = ['@mention attack']
        (saved / EVIDENCE).write_text(json.dumps(payload))
    elif case == 'conformance-case':
        payload = json.loads((saved / EVIDENCE).read_text())
        payload['integrations'][0]['conformance'] = {'x': 'passed **certified**'}
        (saved / EVIDENCE).write_text(json.dumps(payload))
    elif case == 'swapped-candidate':
        write_valid_artifact(saved, candidate=True)
        payload = json.loads((saved / CANDIDATE_EVIDENCE).read_text())
        payload['integrations'][0]['engine'] = '9.9.9'
        (saved / CANDIDATE_EVIDENCE).write_text(json.dumps(payload))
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
    checked = date(2026, 12, 16)
    candidate = decorator_result('3.0.0rc1', steps={4: ['failed body']})
    _, render, render_conformance, write_evidence = _import_status()
    for report in ('STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md'):
        text = render([candidate], checked) if report.startswith('STATUS') else render_conformance([candidate])
        (saved / report).write_text(text)
    write_evidence(saved / CANDIDATE_EVIDENCE, [candidate], checked)
    (saved / 'prerelease-regressions.json').write_text(json.dumps([['decorator', 'step 4: failed body']]) + '\n')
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
    assert '3.0.0rc1' in issues[0]['body'] and 'step 4: failed body' in issues[0]['body']
    assert '@vadim-kyvvu' in issues[0]['body']
    result = stage(repo, saved)
    assert result.returncode == 0, result.stderr
    changed = {'STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md'}
    assert result.stdout.splitlines() == ['list<<END_PATHS', *sorted(changed), 'END_PATHS']
    assert all((repo / name).read_bytes() == (saved / name).read_bytes() for name in changed)
    assert not (repo / EVIDENCE).exists()


def test_checkout_and_archive_cannot_overlap(pair):
    repo, saved = pair
    inside = repo / 'saved'
    shutil.move(saved, inside)
    assert stage(repo, inside).returncode


def test_reports_cannot_claim_certification_for_noncertified_packages(pair):
    repo, saved = pair
    for path, old, new in ((PAGE, 'Status: **verified**', 'Status: **certified**'),
                           ('STATUS.md', '| verified |', '| certified |')):
        (saved / path).write_text((saved / path).read_text().replace(old, new))
        assert stage(repo, saved).returncode
        write_valid_artifact(saved)
        for name in (*REPORTS, PAGE):
            shutil.copyfile(saved / name, repo / name)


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
    workflow = yaml.safe_load((workflows / 'status.yml').read_text())
    assert workflow['concurrency']['cancel-in-progress'] == "${{ github.event_name == 'pull_request' }}"
    assert 'github.event.pull_request.number || github.run_id' in workflow['concurrency']['group']
    jobs = workflow['jobs']
    assert set(jobs) == {'status', 'report-regressions', 'propose', 'status-proposal'}
    generate = jobs['status']
    assert generate['permissions'] == {'contents': 'read'}
    assert 'secrets.' not in str(generate)
    steps = generate['steps']
    compute = next(step['run'] for step in steps if step.get('name') == 'Compute statuses')
    assert '-m kyvvu_integration_tests.status' in compute and '--candidate' not in compute
    assert '--evidence status-evidence.json' in compute
    candidate = next(step['run'] for step in steps if step.get('name') == 'Compute prerelease status')
    assert '--parallel' in compute and '--parallel' in candidate
    assert '--candidate' in candidate and '--no-update-pages' in candidate
    assert '--output STATUS-PRERELEASE.md' in candidate
    assert '--evidence status-prerelease-evidence.json' in candidate
    upload = steps[-1]
    assert upload['uses'].startswith('actions/upload-artifact@')
    assert upload['with']['archive'] and upload['with']['if-no-files-found'] == 'error'
    assert upload['with']['name'] == 'integration-status-${{ github.run_attempt }}'
    assert {EVIDENCE, CANDIDATE_EVIDENCE, REGRESSIONS, *REPORTS, 'prerelease-regressions.json',
            'STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md', 'frameworks/*/README.md',
            'frameworks/*/docs/index.md', 'harnesses/*/README.md', 'harnesses/*/docs/index.md'
            } == set(upload['with']['path'].splitlines())
    assert generate['outputs']['artifact-id'] == '${{ steps.' + upload['id'] + '.outputs.artifact-id }}'
    trusted = ("needs.status.result == 'success' && (github.event_name == 'schedule' || "
               "github.event_name == 'workflow_dispatch') && github.ref == 'refs/heads/main'")
    for name, permissions in [('report-regressions', {'issues': 'write'}), ('propose', {})]:
        job = jobs[name]
        assert job['if'] == trusted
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
    paths, tree, app, proposal = jobs['propose']['steps'][-4:]
    assert [step['id'] for step in (paths, tree, app, proposal)] == ['paths', 'expected-tree', 'app', 'proposal']
    assert 'stage-status-proposal.py' in paths['run'] and 'GITHUB_OUTPUT' in paths['run']
    nonempty = "steps.paths.outputs.list != ''"
    assert tree['if'] == app['if'] == proposal['if'] == nonempty
    assert tree['env']['PROPOSAL_PATHS'] == '${{ steps.paths.outputs.list }}'
    assert '${{' not in tree['run']
    assert jobs['propose']['outputs'] == {
        'pull-request-number': '${{ steps.proposal.outputs.pull-request-number }}',
        'pull-request-head-sha': '${{ steps.proposal.outputs.pull-request-head-sha }}',
        'expected-tree': '${{ steps.expected-tree.outputs.tree }}',
    }
    record = jobs['status-proposal']
    assert record['needs'] == 'propose' and record['permissions'] == {}
    assert record['if'] == ("needs.propose.result == 'success' && github.event_name == 'schedule' && "
                            "github.ref == 'refs/heads/main' && needs.propose.outputs.pull-request-number != ''")
    assert record['name'] == ('status-proposal ${{ needs.propose.outputs.pull-request-number }} '
                              '${{ needs.propose.outputs.pull-request-head-sha }} ${{ needs.propose.outputs.expected-tree }}')
    guard, = record['steps']
    assert guard['env'] == {'PR_NUMBER': '${{ needs.propose.outputs.pull-request-number }}',
                            'PR_HEAD': '${{ needs.propose.outputs.pull-request-head-sha }}',
                            'EXPECTED_TREE': '${{ needs.propose.outputs.expected-tree }}'}
    assert '${{' not in guard['run'] and 'secrets.' not in str(record)
    assert app['uses'].startswith('actions/create-github-app-token@')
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

    fail_step(saved, 17, 'event oversized')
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


def test_unreleased_engine_from_evidence_reaches_issues(pair, monkeypatch):
    repo, saved = pair
    engine = '75b75e73c82801c27e23f72188b56d1adfc259a3 (unreleased)'
    fail_step(saved, 4, 'blocked', engine)
    issues = []
    reporter = load_script()

    def fake_gh(*args):
        if args[:2] == ('issue', 'list'):
            return issues
        issues.append({'body': Path(args[args.index('--body-file') + 1]).read_text(),
                       'title': args[args.index('--title') + 1]})
    monkeypatch.setattr(reporter, 'gh', fake_gh)
    reporter.publish_from_artifact(repo, saved, 'example/project')
    assert engine in issues[0]['title'] and engine in issues[0]['body']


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
    write_valid_artifact(saved, result=decorator_result(certified=True))
    (saved / PAGE).write_text((saved / PAGE).read_text().replace('Status: **verified**', 'Status: **certified**'))
    for name in (*REPORTS, PAGE):
        shutil.copyfile(saved / name, repo / name)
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
    {'schema': 2}, {'extra': 1}, {'checked': '19 Dec 2026'},
])
def test_exact_evidence_types_and_engine_length(pair, bad):
    repo, saved = pair
    engine = '5' * 64
    write_valid_artifact(saved, result=decorator_result(engine))
    for name in REPORTS:
        shutil.copyfile(saved / name, repo / name)
    assert stage(repo, saved).returncode == 0
    payload = json.loads((saved / EVIDENCE).read_text())
    (saved / EVIDENCE).write_text(json.dumps(payload | bad))
    assert stage(repo, saved).returncode


def test_regression_diagnostics_are_bounded(pair):
    repo, saved = pair
    limit = 'step 1: failure'.ljust(32000)
    fail_step(saved, 1, limit.removeprefix('step 1: '))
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

def test_only_documented_host_citations_can_enter_conformance(pair):
    repo, saved = pair
    case = 'domain_allowlist/decisions.yaml'
    text = 'passed; blocked step.exec execute (HookAborted); unreachable after block: none; host contract: '
    reference = 'https://github.com/crewAIInc/crewAI/blob/main/lib/crewai/src/crewai/hooks/dispatch.py'
    for suffix in [reference, reference + '/other', 'https://example.org/', reference + '\nextra']:
        write_valid_artifact(saved, result=decorator_result(conformance={case: text + suffix}))
        accepted = stage(repo, saved).returncode == 0
        assert accepted == (suffix == reference)


def test_diagnostics_and_steps_have_inclusive_limits():
    artifact = load_script().artifact
    for message in ('x', 'x' * 32000):
        assert artifact.check_text(message) == message
    for bad in (None, '', 'x' * 32001, 'line\nnext', '@user', '<b>'):
        with pytest.raises(ValueError):
            artifact.check_text(bad)
    assert artifact.check_steps({'17': ['x'] * 32}) == {17: ['x'] * 32}
    for bad in ([], {'18': []}, {'0': []}, {'5': ['x'] * 33}, {'4': 'text'}):
        with pytest.raises(ValueError):
            artifact.check_steps(bad)
    for version in [None, '4' * 65, '1.0rc0+', '1.2.3\n', 'not-an-engine']:
        with pytest.raises(ValueError):
            artifact.check_version(version)


def test_conformance_inventory_fields_are_bounded():
    check = load_script().artifact.check_conformance
    largest = {'case/' + str(i).zfill(190) + '.yaml': 'passed' for i in range(512)}
    assert check(largest) == largest
    assert check({'suite/case.yaml': 'failed: error'})
    invalid = [{**largest, 'extra/file.yaml': 'passed'}, {'a/' + 'b' * 194 + '.yaml': 'passed'},
               {'x.yaml': 'passed'}, {'a/b.yaml': 'unknown'}, [], {'../d.yaml': 'passed'}]
    for entry in invalid:
        with pytest.raises(ValueError):
            check(entry)


def test_legacy_reporter_refuses_unknown_packages_or_malformed_diagnostics(pair, monkeypatch):
    repo, _ = pair
    reporter = load_script()
    monkeypatch.setattr(reporter, 'gh', lambda *_: pytest.fail('must validate before any GitHub call'))
    ok = ['decorator', 'step 17: error']
    reporter.publish(repo, [], '2.0.2', 'example/project')
    for malformed in [None, [None], [[1, ok[1]]], [ok, ok], [['unknown', ok[1]]], [['a', 'b', 'c']]]:
        with pytest.raises(ValueError):
            reporter.publish(repo, malformed, '2.0.2', 'example/project')
    for reason in (None, 'step 17: x'.ljust(32001), 'step 18: x', 'step 1: x\0bad'):
        with pytest.raises(ValueError):
            reporter.publish(repo, [['decorator', reason]], '2.0.2', 'example/project')


def test_malformed_manifests_do_not_control_badges_or_certification(pair):
    repo, saved = pair
    manifest = (repo / PAGE).with_name('integration.yaml')
    original = manifest.read_text()
    for before, after in [('kind: framework', 'kind: harness'), ('framework: Decorator', 'framework: []'),
                          ('certified: false', 'certified: "true"')]:
        manifest.write_text(original.replace(before, after))
        with pytest.raises(ValueError):
            load_script().artifact.packages(repo)
        assert stage(repo, saved).returncode
    manifest.write_text(original)
    (repo / PAGE).write_text('No status block\n')
    assert stage(repo, saved).returncode


def test_reject_ambiguous_evidence_even_when_saved_pages_are_unchanged(pair):
    repo, saved = pair
    artifact = load_script().artifact
    path = saved / EVIDENCE
    good = json.loads(path.read_text())
    entry, = good['integrations']
    for entries in [[], [entry, entry], None, {'decorator': entry}, [None], [dict(entry, extra=1)],
                    [dict(entry, name='other')]]:
        path.write_text(json.dumps(dict(good, integrations=entries)))
        with pytest.raises(ValueError):
            artifact.load(repo, saved)
    path.write_text(json.dumps(dict(good, integrations=[])))
    with pytest.raises(ValueError):
        artifact.parse_evidence(path, {})
    path.write_text('{"schema": 1, ' + json.dumps(good)[1:])
    with pytest.raises(ValueError):
        artifact.load(repo, saved)
