"""Status is derived from complete, passing step evidence, never self-declared."""
from datetime import date
from pathlib import Path

import pytest

from kyvvu_integration_tests.status import Result, compare, render, status


def test_missing_steps_are_contributed_and_named() -> None:
    result = Result("example", "framework", False, "2.0.0", {1: []})
    assert status(result) == "contributed"
    assert result.missing == [*range(2, 12), 14, 15, 16, 17]
    assert "step 4" in render([result], date(2026, 12, 1))


def test_certification_requires_every_step() -> None:
    complete = {step: [] for step in range(1, 18)}
    assert status(Result("harness", "harness", True, "2.0.0", complete)) == "certified"
    from kyvvu_integration_tests.status import validate_certification

    incomplete = Result("harness", "harness", True, "2.0.0", {1: []})
    assert status(incomplete) == "contributed"
    with pytest.raises(ValueError, match="not verified"):
        validate_certification([incomplete])


def test_failing_step_downgrades_and_reports_regression(tmp_path: Path) -> None:
    passing = Result("host", "framework", False, "2.0.0", {step: [] for step in (*range(1, 12), 14, 15, 16, 17)})
    previous = render([passing], date(2026, 11, 30))
    failing = Result("host", "framework", False, "2.1.0rc1", {**passing.steps, 4: ["block ran body"]})
    assert status(failing) == "contributed"
    regressions = compare(previous, [failing])
    assert len(regressions) == 1
    assert "step 4: block ran body" in regressions[0][1]
    assert compare(render([failing], date.today()), [failing]) == []


def test_skip_is_missing_evidence() -> None:
    from kyvvu_integration_tests.reporting import Evidence

    evidence = Evidence()
    evidence.record("TestIntegration::test_step_4_decisions", "skipped", "unsupported")
    assert evidence.steps == {4: ["skipped: unsupported"]}
    evidence.record("TestIntegration::test_step_4_another", "passed", "")
    assert evidence.steps[4] == ["skipped: unsupported"]


def test_noop_host_replay_cannot_verify_conformance(tmp_path: Path) -> None:
    from kyvvu_integration_tests.conformance import ConformanceEvidence, Observation, check_case

    case = tmp_path / 'case.yaml'
    case.write_text('action_sequence:\n- action: {kind: step.exec, action_id: blocked}\n  expect: block\n')
    with pytest.raises(AssertionError, match='not every case step'):
        check_case(case, ConformanceEvidence([], [], []))
    observation = Observation({'kind': 'step.exec', 'action_id': 'blocked'}, 'block', True)
    with pytest.raises(AssertionError, match='before the body'):
        check_case(case, ConformanceEvidence([observation], [], []))
    stopped = Observation(observation.intended, 'block', False)
    with pytest.raises(AssertionError, match='step 8.*exporter'):
        check_case(case, ConformanceEvidence([stopped], [], []))
    exported = [{'action_id': 'blocked', 'kind': 'step.exec'}]
    check_case(case, ConformanceEvidence([stopped], exported, ['kyvvu_engine.io.platform']))
    with pytest.raises(AssertionError, match='outside the engine'):
        check_case(case, ConformanceEvidence([stopped], exported, ['integration.http']))


def test_conformance_source_matches_workspace_pin() -> None:
    import tomllib
    from kyvvu_integration_tests.engine_source import cases, engine_source

    root = Path(__file__).resolve().parents[3]
    source = engine_source(root)
    pin = tomllib.loads((root / 'pyproject.toml').read_text())['tool']['uv']['sources']['kyvvu-engine']['rev']
    import subprocess
    import shutil
    git = shutil.which("git")
    assert git
    head = subprocess.check_output(  # noqa: S603 - fixed read-only git command
        [git, "-C", str(source), "rev-parse", "HEAD"], text=True,
    )
    assert head.strip() == pin
    assert len(cases(root)) >= 47
    assert not (root / 'conformance/aag').exists()


def test_source_resolver_rejects_a_modified_checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess
    import tomllib
    from kyvvu_integration_tests import engine_source as source_module

    root = Path(__file__).resolve().parents[3]
    pin = tomllib.loads((root / 'pyproject.toml').read_text())['tool']['uv']['sources']['kyvvu-engine']['rev']
    (tmp_path / 'conformance/policies').mkdir(parents=True)
    monkeypatch.setenv('KYVVU_ENGINE_SOURCE', str(tmp_path))

    def modified(command, **kwargs):
        if 'rev-parse' in command:
            return subprocess.CompletedProcess(command, 0, stdout=pin + '\n')
        return subprocess.CompletedProcess(command, 1, stdout='')

    monkeypatch.setattr(source_module.subprocess, 'run', modified)
    with pytest.raises(ValueError, match='modified'):
        source_module.engine_source(root)


def test_discovery_rejects_a_package_at_the_repository_root(tmp_path: Path) -> None:
    from kyvvu_integration_tests.status import discover

    package = tmp_path / 'misplaced'
    package.mkdir()
    (package / 'integration.yaml').write_text('kind: framework\n')
    with pytest.raises(ValueError, match='step 1'):
        discover(tmp_path)


def test_discovery_ignores_skeletons_and_virtual_environments(tmp_path: Path) -> None:
    from kyvvu_integration_tests.status import discover

    for folder in ('utilities/skeletons/framework', '.venv/fake', 'frameworks/example'):
        package = tmp_path / folder
        package.mkdir(parents=True)
        (package / 'integration.yaml').write_text('kind: framework\n')
    assert discover(tmp_path) == [tmp_path / 'frameworks/example']


@pytest.mark.parametrize(('body', 'message'), [
    ('def helper():\n    pass\n', 'no native acceptance tests collected'),
    ('import pytest\ndef test_pending():\n    pytest.skip("pending")\n', 'acceptance test skipped'),
])
def test_empty_or_skipped_native_acceptance_cannot_verify(tmp_path: Path, body: str, message: str) -> None:
    from kyvvu_integration_tests.verification import native_tests

    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'verification.yaml').write_text('steps: {10: [tests/test_native.py]}\n')
    (tests / 'test_native.py').write_text(body)
    with pytest.raises(AssertionError, match=message):
        native_tests(tmp_path, 10)


def test_a_missing_constituent_fails_its_step():
    from kyvvu_integration_tests.reporting import Evidence

    evidence = Evidence()
    evidence.record('Test::test_step_3_fixture', 'passed', '')
    evidence.require(['test_step_3_fixture', 'test_step_3_purity'])
    assert 'test_step_3_purity' in evidence.steps[3][0]


def test_native_selection_environment_cannot_remove_a_required_test(tmp_path, monkeypatch):
    from kyvvu_integration_tests.verification import native_tests

    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'verification.yaml').write_text('steps: {10: [tests/test_native.py]}\n')
    (tests / 'test_native.py').write_text('def test_keep(): pass\ndef test_required(): assert False\n')
    monkeypatch.setenv('PYTEST_ADDOPTS', '-k keep')
    with pytest.raises(AssertionError, match='native acceptance tests failed'):
        native_tests(tmp_path, 10)


def test_reporting_rejects_one_deselected_constituent(tmp_path):
    import json
    import subprocess
    import sys
    from kyvvu_integration_tests.reporting import clean_environment

    tests = tmp_path / 'test_contract.py'
    tests.write_text('def test_step_3_fixture(): pass\ndef test_step_3_purity(): pass\n')
    report = tmp_path / 'evidence.json'
    environment = {**clean_environment(), 'KYVVU_STATUS_REPORT': str(report),
                   'KYVVU_STATUS_INVENTORY': json.dumps(['test_step_3_fixture', 'test_step_3_purity'])}
    subprocess.run(  # noqa: S603 - fixed pytest command over local fixture
        [sys.executable, '-m', 'pytest', str(tests), '-k', 'fixture', '-q',
                    '-p', 'kyvvu_integration_tests.reporting'], env=environment, check=True)
    failures = json.loads(report.read_text())['3']
    assert failures == ['missing: required test did not pass: test_step_3_purity']


def test_native_deselection_cannot_pass_with_another_test_surviving(tmp_path):
    from kyvvu_integration_tests.verification import native_tests

    tests = tmp_path / 'tests'
    tests.mkdir()
    (tests / 'verification.yaml').write_text('steps: {10: [tests/test_native.py]}\n')
    (tests / 'test_native.py').write_text('def test_keep(): pass\ndef test_required(): pass\n')
    (tests / 'conftest.py').write_text(
        'def pytest_collection_modifyitems(items):\n'
        '    items[:] = [item for item in items if "required" not in item.name]\n'
    )
    with pytest.raises(AssertionError, match='failed or deselected'):
        native_tests(tmp_path, 10)


@pytest.mark.parametrize('candidate', [False, True])
def test_release_regression_updates_badges_while_candidate_stays_separate(tmp_path, monkeypatch, candidate):
    import json
    import sys
    from kyvvu_integration_tests import status as runner

    package = tmp_path / 'frameworks/host'
    package.mkdir(parents=True)
    (package / 'integration.yaml').write_text('name: host\nkind: framework\ncertified: false\n')
    page = package / 'README.md'
    original = '# Host\n\n<!-- BEGIN GENERATED STATUS -->\nStatus: **verified**\n<!-- END GENERATED STATUS -->\n'
    page.write_text(original)
    (tmp_path / 'STATUS.md').write_text('Current released engine results\n')
    (tmp_path / 'CONFORMANCE.md').write_text('Current released engine conformance\n')
    failed = Result('host', 'framework', True, '2.1.0rc1' if candidate else '2.1.0',
                    {step: [] if step != 4 else ['blocked body ran'] for step in range(1, 12)})
    previous = tmp_path / 'previous.md'
    evidence = tmp_path / 'evidence.json'
    regressions = tmp_path / 'regressions.json'

    def evaluate(path, engine, parallel):
        assert path == package and engine == failed.engine and parallel
        return failed

    monkeypatch.setattr(runner, 'evaluate', evaluate)
    monkeypatch.setattr(runner, 'install_baseline', lambda *args: '2.1.0')
    monkeypatch.setattr(runner, 'version', lambda name: '2.1.0rc1')
    arguments = ['status', str(tmp_path), '--parallel', '--previous', str(previous),
                 '--regressions', str(regressions), '--evidence', str(evidence)]
    if candidate:
        previous.write_text('| host | framework | certified | 2.0.0 |\n')
        arguments += ['--candidate', '--allow-certification-loss', '--no-update-pages',
                      '--output', str(tmp_path / 'STATUS-PRERELEASE.md'),
                      '--conformance-output', str(tmp_path / 'CONFORMANCE-PRERELEASE.md')]
    monkeypatch.setattr(sys, 'argv', arguments)
    if candidate:
        runner.main()
        assert page.read_text() == original
        assert (tmp_path / 'STATUS.md').read_text() == 'Current released engine results\n'
        assert (tmp_path / 'CONFORMANCE.md').read_text() == 'Current released engine conformance\n'
        assert 'contributed' in (tmp_path / 'STATUS-PRERELEASE.md').read_text()
    else:
        with pytest.raises(ValueError, match='certified: true but not verified'):
            runner.main()
        assert '**contributed**' in page.read_text()
        assert '| contributed | 2.1.0 |' in (tmp_path / 'STATUS.md').read_text()
    report = json.loads(evidence.read_text())
    assert report['schema'] == 1
    assert report['integrations'][0]['steps']['4'] == ['blocked body ran']
    expected = [['host', '\n'.join(failed.failures)]] if candidate else []
    assert json.loads(regressions.read_text()) == expected


@pytest.mark.parametrize('invalid', ['--no-update-pages', '--output', '--conformance-output', 'shared', 'swapped'])
def test_parallel_candidate_requires_separate_reports_before_running(tmp_path, monkeypatch, invalid):
    import sys
    from kyvvu_integration_tests import status as runner

    package = tmp_path / 'frameworks/host'
    package.mkdir(parents=True)
    (package / 'integration.yaml').touch()
    published = tmp_path / 'published'
    published.write_text('current')
    (tmp_path / 'STATUS.md').symlink_to(published)
    options = {
        '--no-update-pages': [],
        '--output': [str(tmp_path / 'candidate.md')],
        '--conformance-output': [str(tmp_path / 'candidate-conformance.md')],
    }
    if invalid == 'shared':
        options['--output'] = options['--conformance-output']
    if invalid == 'swapped':
        options['--output'] = [str(tmp_path / 'CONFORMANCE.md')]
        options['--conformance-output'] = [str(tmp_path / 'STATUS.md')]
    args = ['status', str(tmp_path), '--candidate', '--parallel']
    for flag, values in options.items():
        if flag != invalid:
            args.extend([flag, *values])
    monkeypatch.setattr(sys, 'argv', args)
    with pytest.raises(SystemExit) as error:
        runner.main()
    assert error.value.code == 2
    assert published.read_text() == 'current'
    assert list(tmp_path.glob('*.md')) == [tmp_path / 'STATUS.md']


def test_a_parametrized_step_passes_only_when_every_variant_passes():
    from kyvvu_integration_tests.reporting import Evidence

    passing = Evidence()
    passing.record('Test::test_step_6_example_runs_offline[example]', 'passed', '')
    passing.record('Test::test_step_6_example_runs_offline[skill]', 'passed', '')
    passing.require(['test_step_6_example_runs_offline'])
    assert passing.steps == {6: []}

    failing = Evidence()
    failing.record('Test::test_step_6_example_runs_offline[example]', 'passed', '')
    failing.record('Test::test_step_6_example_runs_offline[skill]', 'failed', 'blocked')
    failing.require(['test_step_6_example_runs_offline'])
    assert any('required test did not pass' in m for m in failing.steps[6])


@pytest.mark.parametrize('kind,old_steps', [('framework', 11), ('harness', 13)])
def test_enforcement_guarantees_are_required_for_verification(kind, old_steps):
    previous = {step: [] for step in range(1, old_steps + 1)}
    result = Result('host', kind, False, '2.0.0', previous)
    assert result.missing == [14, 15, 16, 17]
    assert status(result) == 'contributed'


@pytest.mark.parametrize('kind', ['framework', 'harness'])
def test_oversized_event_evidence_is_required(kind):
    complete_before_d = {step: [] for step in range(1, 17)}
    result = Result('host', kind, False, '2.0.0', complete_before_d)
    assert result.missing == [17]
    assert status(result) == 'contributed'
    passing = Result('host', kind, False, '2.0.0', {**complete_before_d, 17: []})
    assert status(passing) == 'verified'
    assert 'D: oversized events (17)' in render([passing], date(2026, 12, 2))



def test_display_names_preserve_slug_regression_tracking():
    from kyvvu_integration_tests.status import render_conformance

    passing = Result("claude-code", "harness", False, "2.0.0",
                     {step: [] for step in range(1, 18)}, display_name="Claude Code")
    previous = render([passing], date(2026, 12, 8))
    assert "| Claude Code (`claude-code`) | harness | verified |" in previous
    assert "## Claude Code (`claude-code`)" in render_conformance([passing])
    failing = Result("claude-code", "harness", False, "2.0.0", {1: []}, display_name="Claude Code")
    assert compare(previous, [failing])[0][0] == "claude-code"
    legacy = previous.replace("Claude Code (`claude-code`)", "claude-code")
    assert compare(legacy, [failing])[0][0] == "claude-code"


def test_readme_status_link_works_outside_checkout(tmp_path):
    from kyvvu_integration_tests.status import update_pages

    package = tmp_path / "frameworks/kyvvu-decorator"
    (package / "docs").mkdir(parents=True)
    (package / "README.md").write_text("# Decorator\n")
    (package / "docs/index.md").write_text("# Decorator\n")
    result = Result("decorator", "framework", False, "2.0.0", {})
    update_pages(package, result)
    expected = "https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md"
    assert f"[suite results]({expected})" in (package / "README.md").read_text()
    assert "[suite results](../../../STATUS.md)" in (package / "docs/index.md").read_text()
