"""Conformance uses real host capture, enforcement and engine export."""
from pathlib import Path

import pytest

from kyvvu_integration_tests.conformance import ConformanceEvidence, check_case
from kyvvu_integration_tests.engine_source import engine_source

ROOT = Path(__file__).resolve().parents[3]


def test_not_applicable_requires_an_explanation():
    with pytest.raises(ValueError, match='reason'):
        ConformanceEvidence([], [], [], not_applicable=' ')


def test_registration_cases_can_be_reported_as_not_applicable():
    path = engine_source(ROOT) / 'conformance/policies/field_not_empty/support-registration-refusal.yaml'
    check_case(path, ConformanceEvidence([], [], [], not_applicable='Agent hooks do not register agents.'))



def test_cases_continue_after_a_failure_and_report_not_applicable(tmp_path, monkeypatch):
    from kyvvu_integration_tests import verification
    paths = [tmp_path / name / 'case.yaml' for name in ('first', 'second', 'third')]
    visited = []

    def driver(path):
        visited.append(path)
        if path == paths[0]:
            raise AssertionError('body ran despite block')
        if path == paths[1]:
            return ConformanceEvidence([], [], [], not_applicable='No registration hook.')
        return ConformanceEvidence([], [], [])

    monkeypatch.setattr(verification, 'cases', lambda _: paths)
    monkeypatch.setattr(verification, 'check_case', lambda *_: None)
    results = verification.conformance_results(tmp_path, driver)
    assert visited == paths
    assert results['first/case.yaml'] == 'failed: body ran despite block'
    assert results['second/case.yaml'] == 'not applicable: No registration hook.'
    assert results['third/case.yaml'] == 'passed'


def test_an_entirely_not_applicable_suite_never_grants_verification(tmp_path, monkeypatch):
    from kyvvu_integration_tests import verification
    monkeypatch.setattr(verification, 'cases', lambda _: [tmp_path / 'registration/case.yaml'])
    check = verification.VerificationTests()
    check.package = tmp_path / 'frameworks/example'
    check.conformance = lambda _: ConformanceEvidence([], [], [], not_applicable='No registration hook.')
    with pytest.raises(AssertionError, match='no applicable conformance cases'):
        check.test_step_4_conformance_in_host()


def terminal_case(tmp_path):
    from kyvvu_integration_tests.conformance import Observation
    path = tmp_path / 'case.yaml'
    path.write_text('action_sequence:\n'
                    '- action: {kind: step.exec, action_id: first}\n  expect: allow\n'
                    '- action: {kind: step.exec, action_id: blocked}\n  expect: block\n'
                    '- action: {kind: step.exec, action_id: later}\n  expect: allow\n')
    observations = [Observation({'kind': 'step.exec', 'action_id': 'first'}, 'allow', True),
                    Observation({'kind': 'step.exec', 'action_id': 'blocked'}, 'block', False,
                                native_exception='host.NativeAbort')]
    return path, ConformanceEvidence(observations, [item.intended for item in observations], [],
                                     stops_on_block=True, block_reference='https://example.org/host/abort')


def test_terminal_block_reports_only_the_unreachable_suffix(tmp_path, monkeypatch):
    from kyvvu_integration_tests import verification
    path, evidence = terminal_case(tmp_path)
    monkeypatch.setattr(verification, 'cases', lambda _: [path])
    result = verification.conformance_results(tmp_path, lambda _: evidence)[f'{tmp_path.name}/case.yaml']
    assert result.startswith('passed;')
    assert 'unreachable after block: action 3 (step.exec later)' in result
    assert 'host.NativeAbort' in result


@pytest.mark.parametrize('defect', ['missing_block', 'body_ran', 'no_native_exception', 'missing_export',
                                   'missing_prefix', 'wrong_decision', 'continued', 'undeclared', 'no_citation'])
def test_terminal_block_does_not_hide_failed_evidence(tmp_path, defect):
    from dataclasses import replace
    path, evidence = terminal_case(tmp_path)
    first, blocked = evidence.observations
    changes = {
        'missing_block': {'observations': [first]},
        'body_ran': {'observations': [first, replace(blocked, body_executed=True)]},
        'no_native_exception': {'observations': [first, replace(blocked, native_exception=None)]},
        'missing_export': {'exported': []},
        'missing_prefix': {'observations': [blocked]},
        'wrong_decision': {'observations': [replace(first, decision='warn'), blocked]},
        'continued': {'observations': [first, blocked, first]},
        'undeclared': {'stops_on_block': False},
        'no_citation': {'block_reference': None},
    }
    with pytest.raises(AssertionError):
        check_case(path, replace(evidence, **changes[defect]))


@pytest.mark.parametrize('kind', ['task.start', 'step.message', 'step.model'])
def test_unexpected_terminal_block_of_an_extra_host_action_fails(tmp_path, kind):
    from dataclasses import replace
    from kyvvu_integration_tests.conformance import Observation
    path, evidence = terminal_case(tmp_path)
    early = Observation({'kind': kind, 'action_id': 'host-boundary'}, 'block', False,
                        native_exception='host.NativeAbort')
    evidence = replace(evidence, observations=[early], exported=[early.intended])
    with pytest.raises(AssertionError, match="expected allow, got block"):
        check_case(path, evidence)


@pytest.mark.parametrize("expected", ["allow", "warn"])
def test_unexpected_block_fails_instead_of_truncating_the_fixture(tmp_path, expected):
    from dataclasses import replace
    path, evidence = terminal_case(tmp_path)
    path.write_text(path.read_text().replace('expect: allow', f'expect: {expected}', 1))
    early = replace(evidence.observations[0], decision='block', body_executed=False,
                    native_exception='host.NativeAbort')
    with pytest.raises(AssertionError, match=f"expected {expected}, got block"):
        check_case(path, replace(evidence, observations=[early]))


def test_implicit_boundary_block_is_unexpected_even_without_action_ids(tmp_path):
    from kyvvu_integration_tests.conformance import Observation
    path = tmp_path / 'case.yaml'
    path.write_text('action_sequence:\n'
                    '- action: {kind: task.end, task_id: task}\n  expect: allow\n')
    blocked = Observation({'kind': 'task.start', 'task_id': 'task'}, 'block', False,
                          native_exception='host.NativeAbort')
    evidence = ConformanceEvidence([blocked], [blocked.intended], [], stops_on_block=True,
                                   block_reference='https://example.org/host/abort')
    with pytest.raises(AssertionError, match="expected allow, got block"):
        check_case(path, evidence)
