"""A pinned case reaches the real host, engine and exporter."""
from pathlib import Path
import pytest

from kyvvu_integration_tests.conformance import check_case
from kyvvu_integration_tests.engine_source import engine_source
from kyvvu_integration_tests.host_conformance import crewai


@pytest.mark.parametrize("case", [
    "sequence_forbidden/scenario-05-forbidden-pipeline.yaml",
    "step_directly_preceded_by/scenario-07-lifecycle.yaml",
    "step_directly_preceded_by/scenario-09-intervening-model.yaml",
    "step_forbidden_for_classification/scenario-06-classification.yaml",
    "usage_budget/decisions.yaml",
    "step_requires_gate/bound-action.yaml",
    "step_requires_gate/bound-parallel.yaml",
    "step_requires_gate/bound-window.yaml",
    "working_hours_only/scenario-06-recorded-hours.yaml",
])
def test_real_crew_reaches_actions_after_model_and_gate(case):
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies" / case
    evidence = crewai(path)
    assert evidence.not_applicable is None
    check_case(path, evidence)


def test_real_host_enforces_a_pinned_case():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/domain_allowlist/decisions.yaml"
    evidence = crewai(path)
    check_case(path, evidence)
    operations = [step for step in evidence.observations
                  if step.intended.get('action_id') in {'action-1', 'action-2'}]
    assert [step.body_executed for step in operations] == [True, False]
    assert len(evidence.exported) >= 2


def test_replay_task_switches_own_their_native_event_scope():
    from crewai.events.event_context import event_scope
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/step_directly_preceded_by/scenario-07-task-isolation.yaml'
    with event_scope('unrelated-native-run', 'crew_kickoff_started'):
        evidence = crewai(path)
    check_case(path, evidence)


def test_conformance_gate_asks_through_crewai(monkeypatch):
    from crewai.hooks import ToolCallHookContext

    prompts = []
    native = ToolCallHookContext.request_human_input

    def request(call, **kwargs):
        prompts.append(kwargs["prompt"])
        return native(call, **kwargs)

    monkeypatch.setattr(ToolCallHookContext, "request_human_input", request)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/step_directly_preceded_by/scenario-07-task-isolation.yaml"
    check_case(path, crewai(path))
    assert prompts, "A recorded gate is not proof of CrewAI asking for approval"


def test_recorded_crew_inputs_outputs_and_boundaries_are_replayed():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/execution_max_steps/demo-crewai-research.yaml"
    evidence = crewai(path)
    assert evidence.not_applicable is None
    check_case(path, evidence)


def test_conformance_observes_real_crewai_execution(monkeypatch):
    from crewai import Crew

    calls = []
    kickoff = Crew.kickoff

    def observed(self, *args, **kwargs):
        calls.append(self)
        return kickoff(self, *args, **kwargs)

    monkeypatch.setattr(Crew, 'kickoff', observed)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/domain_allowlist/decisions.yaml'
    check_case(path, crewai(path))
    assert calls, 'Conformance never executed a real Crew'


def test_a_swallowed_host_block_is_failed_evidence(monkeypatch):
    import pytest
    from kyvvu_crewai import KyvvuCrewAIListener
    from crewai.hooks import HookAborted

    kickoff = KyvvuCrewAIListener.kickoff

    def swallow(self, *args, **kwargs):
        try:
            return kickoff(self, *args, **kwargs)
        except HookAborted:
            return 'host swallowed block'

    monkeypatch.setattr(KyvvuCrewAIListener, 'kickoff', swallow)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/domain_allowlist/decisions.yaml'
    with pytest.raises(AssertionError, match='propagate'):
        crewai(path)


def test_a_crew_that_continues_after_a_hard_block_is_failed_evidence(monkeypatch):
    from kyvvu import KyvvuBlockedError

    monkeypatch.setattr("kyvvu_crewai.crewai._needs_only_approval", lambda error: True)
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/domain_allowlist/decisions.yaml"
    with pytest.raises(KyvvuBlockedError):
        crewai(path)


@pytest.mark.parametrize("case", [
    "any_of/decisions.yaml",
    "current_is/decisions.yaml",
    "current_is/source-unavailable-closed.yaml",
    "field_in_list/decisions.yaml",
    "field_matches_regex/decisions.yaml",
    "not/decisions.yaml",
    "step_name_in_allowlist/decisions.yaml",
    "execution_max_steps/scenario-03-bulk-email.yaml",
])
def test_reviewed_host_sequence_exclusions_preserve_enforcement(case):
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies" / case
    excluded = crewai(path)
    assert excluded.not_applicable
    assert not excluded.observations
    from kyvvu_integration_tests.crew_conformance import run_native
    evidence = run_native(path)
    assert evidence.not_applicable is None
    assert evidence.stops_on_block
    with pytest.raises(AssertionError, match="expected allow, got block"):
        check_case(path, evidence)
    blocked = next(item for item in evidence.observations if item.decision == 'block')
    assert blocked.native_exception == 'crewai.hooks.dispatch.HookAborted'
    assert not blocked.body_executed
    prefix = [('task.start', 'crew', 'block', False)]
    if case == 'current_is/source-unavailable-closed.yaml':
        prefix = [('task.start', 'crew', 'allow', False),
                  ('step.message', 'user_input', 'block', False),
                  ('task.error', 'crew', 'allow', False)]
    elif case == 'not/decisions.yaml':
        prefix = [('task.start', 'crew', 'allow', False),
                  ('step.message', 'user_input', 'allow', True),
                  ('step.model', 'scripted', 'block', False)]
    elif case == 'execution_max_steps/scenario-03-bulk-email.yaml':
        prefix = [('task.start', 'crew', 'allow', False),
                  ('step.message', 'user_input', 'allow', True),
                  ('step.model', 'scripted', 'allow', True),
                  ('step.message', 'step_message', 'allow', True),
                  ('step.model', 'scripted', 'allow', True),
                  ('step.message', 'step_message', 'allow', True),
                  ('step.model', 'scripted', 'allow', True),
                  ('step.message', 'step_message', 'block', False)]
        assert blocked.intended['action_id'] == 'action-3'
    assert [(item.intended['kind'], item.intended['step_name'], item.decision, item.body_executed)
            for item in evidence.observations] == prefix
    from kyvvu_integration_tests.suite import contains_fields
    for item in evidence.observations:
        identity = {key: value for key, value in item.intended.items()
                    if key in {'agent_id', 'task_id', 'action_id', 'kind', 'verb', 'step_name'}}
        if identity['kind'].startswith('task.'):
            identity.pop('action_id', None)
        assert any(contains_fields(record, identity) for record in evidence.exported)


def test_expected_terminal_block_reports_only_the_unreachable_suffix():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / "conformance/policies/step_requires_gate/scenario-01-gate-states.yaml"
    evidence = crewai(path)
    assert evidence.not_applicable is None
    assert evidence.stops_on_block
    assert check_case(path, evidence)
    blocked = next(item for item in evidence.observations if item.decision == 'block')
    assert blocked.native_exception == 'crewai.hooks.dispatch.HookAborted'
    assert not blocked.body_executed


def test_model_context_does_not_apply_to_native_kickoff():
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/history_contains/decisions.yaml'
    evidence = crewai(path)
    assert evidence.not_applicable is None
    assert check_case(path, evidence)
    assert [(item.intended['kind'], item.decision) for item in evidence.observations] == [
        ('task.start', 'allow'), ('step.message', 'allow'), ('step.model', 'block'),
    ]
    assert evidence.observations[-1].intended['action_id'] == 'action-1'


def test_changed_excluded_case_requires_review(tmp_path):
    import yaml
    root = Path(__file__).resolve().parents[3]
    path = engine_source(root) / 'conformance/policies/current_is/decisions.yaml'
    case = yaml.safe_load(path.read_text())
    case['policy']['params']['kind'] = 'task.start'
    changed = tmp_path / 'current_is' / 'decisions.yaml'
    changed.parent.mkdir()
    changed.write_text(yaml.safe_dump(case))
    with pytest.raises(ValueError, match='requires review'):
        crewai(changed)
