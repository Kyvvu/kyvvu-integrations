"""A regression creates an actionable issue once, including its code owners."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def load_script():
    spec = importlib.util.spec_from_file_location('status_issues', ROOT / 'scripts/status-issues.py')
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_breaking_prerelease_opens_issue_with_steps_and_owners(monkeypatch):
    from datetime import date
    from kyvvu_integration_tests.status import Result, compare, render

    module = load_script()
    before = Result('decorator', 'framework', False, '2.0.0', {step: [] for step in (*range(1, 12), 14, 15, 16, 17)})
    after = Result('decorator', 'framework', False, '2.1.0rc1', {**before.steps, 4: ['blocked body executed']})
    regressions = compare(render([before], date(2026, 11, 30)), [after])
    issues = []

    def fake_gh(*command):
        if command[:2] == ('issue', 'list'):
            return issues
        assert command[:2] == ('issue', 'create')
        body = Path(command[command.index('--body-file') + 1]).read_text()
        assert 'step 4: blocked body executed' in body
        assert '@vadim-kyvvu' in body
        assert '2.1.0rc1' in body
        issues.append({'body': body})
        return 'https://github.com/example/integrations/issues/1'

    monkeypatch.setattr(module, 'gh', fake_gh)
    module.publish(ROOT, regressions, after.engine, 'example/integrations')
    module.publish(ROOT, regressions, after.engine, 'example/integrations')
    assert len(issues) == 1


def test_certification_requires_latest_owner_approval_of_current_head():
    spec = importlib.util.spec_from_file_location('certification', ROOT / 'scripts/check-certification.py')
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    review = {'id': 1, 'user': {'login': 'owner'}, 'state': 'APPROVED', 'commit_id': 'current'}
    assert module.approved([review], {'owner'}, 'current')
    assert module.approved([review, {**review, 'id': 2, 'state': 'COMMENTED'}], {'owner'}, 'current')
    assert not module.approved([review], {'owner'}, 'new-head')
    assert not module.approved([review], {'stranger'}, 'current')
    assert not module.approved([review, {**review, 'id': 2, 'state': 'CHANGES_REQUESTED'}], {'owner'}, 'current')
    assert module.changed({'certified': False}, {'certified': True})
    assert module.changed({'certified': True}, {'certified': False})
    assert module.changed(None, {'certified': True})
    assert not module.changed(None, {'certified': False})


def test_readme_only_skeletons_remain_contributed_and_list_missing_steps(tmp_path):
    from test_integration_layout import _example_package, check_layout
    from kyvvu_integration_tests.status import evaluate, status

    for kind in ('framework', 'harness'):
        package = _example_package(tmp_path / kind, kind)
        (package / 'README.md').write_text('# Example integration\n')
        check_layout(package)
        result = evaluate(package, '2.0.0')
        assert status(result) == 'contributed'
        assert result.missing == list(result.required)
        assert any('step 4:' in message for message in result.failures)


def test_installed_breaking_engine_prerelease_downgrades_and_creates_issue(tmp_path, monkeypatch):
    """Install a real wheel overlay; an engine import failure must lose verified."""
    from datetime import date
    import json
    import os
    import shutil
    import subprocess
    import sys
    from zipfile import ZipFile

    from kyvvu_integration_tests.status import Result, render

    wheel = tmp_path / 'kyvvu_engine-2.1.0rc1-py3-none-any.whl'
    info = 'kyvvu_engine-2.1.0rc1.dist-info'
    entries = {
        'kyvvu_engine/__init__.py': '__version__ = "2.1.0rc1"\n# Deliberately removed all public engine exports.\n',
        info + '/METADATA': 'Metadata-Version: 2.1\nName: kyvvu-engine\nVersion: 2.1.0rc1\n',
        info + '/WHEEL': 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n',
    }
    entries[info + '/RECORD'] = ''.join(f'{name},,\n' for name in [*entries, info + '/RECORD'])
    with ZipFile(wheel, 'w') as archive:
        for name, content in entries.items():
            archive.writestr(name, content)
    overlay = tmp_path / 'installed'
    subprocess.run([os.environ.get('UV', 'uv'), 'pip', 'install', '--no-deps', '--target', str(overlay), str(wheel)],
                   check=True, capture_output=True, text=True)
    root = tmp_path / 'repository'
    package = root / 'frameworks/kyvvu-decorator'
    (package / 'tests').mkdir(parents=True)
    shutil.copyfile(ROOT / 'frameworks/kyvvu-decorator/integration.yaml', package / 'integration.yaml')
    shutil.copyfile(ROOT / 'frameworks/kyvvu-decorator/tests/test_factory_contract.py',
                    package / 'tests/test_factory_contract.py')
    (package / 'README.md').write_text('# Decorator\n')
    (root / '.github').mkdir()
    shutil.copyfile(ROOT / '.github/CODEOWNERS', root / '.github/CODEOWNERS')
    baseline = tmp_path / 'previous.md'
    baseline.write_text(render([Result('decorator', 'framework', False, '2.0.0',
                                       {step: [] for step in (*range(1, 12), 14, 15, 16, 17)})], date(2026, 11, 30)))
    regressions = tmp_path / 'regressions.json'
    environment = {**os.environ, 'PYTHONPATH': str(overlay)}
    subprocess.run([sys.executable, '-m', 'kyvvu_integration_tests.status', str(root),
                    '--candidate', '--no-update-pages', '--output', str(root / 'STATUS-PRERELEASE.md'),
                    '--conformance-output', str(root / 'CONFORMANCE-PRERELEASE.md'),
                    '--previous', str(baseline), '--regressions', str(regressions)],
                   env=environment, check=True, capture_output=True, text=True)
    table = (root / 'STATUS-PRERELEASE.md').read_text()
    assert '| Decorator (`decorator`) | framework | contributed | 2.1.0rc1 |' in table
    changes = json.loads(regressions.read_text())
    assert len(changes) == 1 and 'step 4:' in changes[0][1]
    module = load_script()
    bodies = []

    def fake_gh(*command):
        if command[:2] == ('issue', 'list'):
            return []
        assert command[:2] == ('issue', 'create')
        bodies.append(Path(command[command.index('--body-file') + 1]).read_text())
        return 'https://github.com/example/integrations/issues/1'

    monkeypatch.setattr(module, 'gh', fake_gh)
    module.publish(root, changes, '2.1.0rc1', 'example/integrations')
    assert len(bodies) == 1 and '@vadim-kyvvu' in bodies[0] and 'step 4:' in bodies[0]


def test_scheduled_status_is_published_through_a_pr():
    import yaml
    workflow = yaml.safe_load((ROOT / '.github/workflows/status.yml').read_text())
    job = workflow['jobs']['status']
    assert job['permissions']['contents'] == 'write'
    assert job['permissions']['pull-requests'] == 'write'
    publication = next(step for step in job['steps'] if step.get('name') == 'Propose generated status update')
    assert "github.event_name != 'pull_request'" in publication['if']
    assert 'matrix.engine' not in publication['if']
    assert 'STATUS_ENGINE_RELEASED' not in (ROOT / '.github/workflows/status.yml').read_text()
    compute = next(step for step in job['steps'] if step.get('name') == 'Compute statuses')
    assert '-m kyvvu_integration_tests.status' in compute['run']
    assert '--candidate' not in compute['run']
    candidate = next(step for step in job['steps'] if step.get('name') == 'Compute prerelease status')
    assert '--candidate' in candidate['run']
    assert '--no-update-pages' in candidate['run']
    assert '--output STATUS-PRERELEASE.md' in candidate['run']
    assert publication['uses'].startswith('peter-evans/create-pull-request@')
    # Organisation policy forbids Actions from opening PRs; the App opens it.
    app = next(step for step in job['steps'] if step.get('id') == 'app')
    assert app['uses'].startswith('actions/create-github-app-token@')
    assert app['if'] in publication['if']
    assert app['with']['permission-pull-requests'] == 'write'
    assert publication['with']['token'] == '${{ steps.app.outputs.token }}'


def test_claude_certification_needs_live_host_evidence_for_current_head(monkeypatch):
    spec = importlib.util.spec_from_file_location('certification', ROOT / 'scripts/check-certification.py')
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def api(path):
        if 'jobs' in path:
            return {'jobs': [{'steps': [{'name': 'Observe real host enforcement', 'conclusion': 'skipped'}]}]}
        return {'workflow_runs': [{'id': 42, 'head_sha': 'current', 'conclusion': 'success'}]}

    monkeypatch.setattr(module, 'api', api)
    assert not module.live_host_verified('example/integrations', 'current')
    monkeypatch.setattr(module, 'api', lambda path: {'jobs': [{'steps': [
        {'name': 'Observe real host enforcement', 'conclusion': 'success'}]}]} if 'jobs' in path else
        {'workflow_runs': [{'id': 42, 'head_sha': 'current', 'conclusion': 'success'}]})
    assert module.live_host_verified('example/integrations', 'current')
    assert not module.live_host_verified('example/integrations', 'new-head')


def test_proposal_names_only_changed_status_files(tmp_path):
    """git add fails on a pathspec that matches nothing, so only existing changes are proposed."""
    import subprocess
    import yaml
    workflow = yaml.safe_load((ROOT / '.github/workflows/status.yml').read_text())
    steps = workflow['jobs']['status']['steps']
    paths = next(step for step in steps if step.get('id') == 'paths')
    publication = next(step for step in steps if step.get('name') == 'Propose generated status update')
    assert publication['with']['add-paths'] == '${{ steps.paths.outputs.list }}'
    assert "steps.paths.outputs.list != ''" in publication['if']

    def git(*args):
        subprocess.run(['git', '-C', str(tmp_path), '-c', 'user.name=T', '-c', 'user.email=test@example.invalid', *args],
                       check=True, capture_output=True)

    for name in ('STATUS.md', 'CONFORMANCE.md', 'frameworks/a/README.md', 'frameworks/a/docs/index.md',
                 'harnesses/b/README.md'):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text('old\n')
    git('init', '-q')
    git('add', '.')
    git('commit', '-qm', 'base')

    def proposed():
        output = tmp_path / 'output'
        output.write_text('')
        subprocess.run(['bash', '-e', '-c', paths['run']], cwd=tmp_path, check=True,
                       env={'GITHUB_OUTPUT': str(output), 'PATH': '/usr/bin:/bin'})
        header, *lines = output.read_text().splitlines()
        name, delimiter = header.split('<<')
        assert name == 'list' and lines[-1] == delimiter
        return set(lines[:-1])

    assert proposed() == set()
    (tmp_path / 'STATUS.md').write_text('new\n')
    (tmp_path / 'frameworks/a/README.md').write_text('new\n')
    (tmp_path / 'STATUS-PRERELEASE.md').write_text('candidate\n')
    (tmp_path / 'status-regressions.json').write_text('[]\n')
    assert proposed() == {'STATUS.md', 'frameworks/a/README.md', 'STATUS-PRERELEASE.md'}
