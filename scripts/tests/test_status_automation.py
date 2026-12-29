"""A regression creates an actionable issue once, including its code owners."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('parallel', [False, True])
def test_status_has_one_writer_and_keeps_missing_and_skipped_evidence(tmp_path, parallel):
    from kyvvu_integration_tests.status import evaluate

    package = tmp_path / 'frameworks/host'
    tests = package / 'tests'
    tests.mkdir(parents=True)
    (package / 'integration.yaml').write_text('name: host\nkind: framework\ncertified: false\n')
    (tests / 'conftest.py').write_text('''
import os

def pytest_configure(config):
    if hasattr(config, "workerinput"):
        # A partial report from any worker would overwrite the shared report.
        os.environ["KYVVU_STATUS_REPORT"] = config.workerinput["workerid"] + ".json"

def pytest_collection_modifyitems(items):
    items[:] = [item for item in items if item.name.startswith(("test_step_1_", "test_step_2_", "test_step_6_"))]
''')
    (tests / 'test_factory_contract.py').write_text(f'''
import os
from pathlib import Path

import pytest

class TestIntegration:
    def test_step_1_kind_and_layout(self, worker_id):
        assert (worker_id != "master") is {parallel}

    def test_step_2_events_captured_or_explained(self):
        Path(os.environ["KYVVU_CONFORMANCE_REPORT"]).write_text('{{"policy": "passed"}}')

    def test_step_6_example_runs_offline(self):
        pytest.skip("missing host")
''')
    result = evaluate(package, '2.0.0', parallel=True) if parallel else evaluate(package, '2.0.0')
    assert result.steps[1] == result.steps[2] == []
    assert result.conformance == {'policy': 'passed'}
    assert any('skipped' in message for message in result.steps[6])
    assert any('missing' in message for message in result.steps[4])
    assert not list(package.glob('gw*.json'))
    assert not (tests / '_status_verification.py').exists()


def test_large_native_batch_distributes_cases_and_rejects_deselection(tmp_path, monkeypatch):
    from kyvvu_integration_tests.verification import native_tests

    tests = tmp_path / 'tests'
    tests.mkdir()
    cases = range(8)
    targets = [f'tests/test_native.py::test_case_{i}' for i in cases]
    (tests / 'verification.yaml').write_text(f'steps: {{15: {targets}}}\n')
    (tests / 'test_native.py').write_text(
        'from pathlib import Path\n' + ''.join(
            f'def test_case_{i}(worker_id): Path("case-{i}").write_text(worker_id)\n' for i in cases
        )
    )

    def run_batch():
        native_tests(tmp_path, 15)
        return {(tmp_path / f'case-{i}').read_text() for i in cases}

    monkeypatch.delenv('PYTEST_XDIST_WORKER', raising=False)
    assert run_batch() == {'master'}
    monkeypatch.setenv('PYTEST_XDIST_WORKER', 'gw0')
    assert run_batch() == {'gw0', 'gw1'}
    (tests / 'conftest.py').write_text(
        'def pytest_collection_modifyitems(items):\n'
        '    items[:] = [item for item in items if item.name != "test_case_7"]\n'
    )
    with pytest.raises(AssertionError, match='failed or deselected.*test_case_7'):
        native_tests(tmp_path, 15)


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
    head, base = 'a' * 40, 'b' * 40
    body = f'Reviewed head {head} against base {base}.'
    review = {'submitted_at': '2026-03-19T13:00:00Z', 'id': 1, 'user': {'login': 'owner'}, 'state': 'APPROVED', 'body': body, 'commit_id': head}
    assert module.approved([review], {'owner'}, head, base, 'contributor')
    assert module.approved([review, {**review, 'id': 2, 'state': 'COMMENTED'}], {'owner'}, head, base, 'contributor')
    assert not module.approved([{**review, 'commit_id': 'c' * 40}], {'owner'}, head, base, 'contributor')
    assert not module.approved([review], {'owner'}, head, base, 'OWNER')
    assert not module.approved([review], {'owner'}, 'c' * 40, base, 'contributor')
    assert not module.approved([review], {'stranger'}, head, base, 'contributor')
    assert not module.approved([review, {**review, 'id': 2, 'state': 'CHANGES_REQUESTED'}], {'owner'}, head, base, 'contributor')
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

def test_claude_certification_needs_live_host_evidence_for_current_head(monkeypatch):
    spec = importlib.util.spec_from_file_location('certification', ROOT / 'scripts/check-certification.py')
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    head = 'd' * 40
    attempt = {'status': 'completed', 'run_attempt': 2, 'head_sha': head, 'conclusion': 'success'}
    result = {'name': 'Observe real host enforcement', 'status': 'completed', 'conclusion': 'skipped'}
    def api(path):
        if 'jobs' in path:
            assert path == 'repos/example/integrations/actions/runs/42/attempts/2/jobs'
            return {'jobs': [dict(attempt, name='live-host', run_id=42, steps=[result])]}
        return {'workflow_runs': [dict(attempt, id=42, event='workflow_dispatch',
                                       repository={'full_name': 'example/integrations'},
                                       path='.github/workflows/certification-live.yml')]}
    monkeypatch.setattr(module, 'api', api)
    assert not module.live_host_verified('example/integrations', head)
    result['conclusion'] = 'success'
    assert module.live_host_verified('example/integrations', head)
    assert not module.live_host_verified('example/integrations', 'e' * 40)
