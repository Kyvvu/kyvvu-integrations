"""Decorator traces use the new agent's default and local override."""
import pytest
from conformance.trace_privacy import AGENT_ID, MARKER, TracePlatform
from kyvvu import Kyvvu


@pytest.mark.parametrize('full', [False, True])
def test_decorator_trace_privacy(monkeypatch, tmp_path, full):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, full)
        kv = Kyvvu(agent_id=AGENT_ID)

        @kv.step(kind='step.model')
        def model(prompt):
            return prompt

        try:
            kv.start_task(task_id='privacy-task')
            assert model(MARKER) == MARKER
            kv.end_task()
            assert kv.runner.flush()
            platform.assert_trace(full=full, kinds=['task.start', 'step.model', 'task.end'])
        finally:
            kv.runner.stop()


def test_payload_setting_keeps_policy_decisions_and_evaluation_counts(monkeypatch, tmp_path):
    import json
    import warnings

    evaluations = []
    for full in (False, True):
        with TracePlatform() as platform:
            platform.configure(monkeypatch, tmp_path, full)
            platform.policies = [{
                'id': 1065, 'name': 'Only approved prompts', 'enabled': True,
                'enforcement_point': 'step_execution', 'rule_type': 'field_in_list',
                'params': {'field': 'input.prompt', 'values': ['approved']}, 'severity': 'low',
            }]
            kv = Kyvvu(agent_id=AGENT_ID)

            @kv.step(kind='step.model')
            def model(prompt):
                return prompt

            try:
                with warnings.catch_warnings():
                    warnings.simplefilter('ignore')
                    kv.start_task(task_id='policy-privacy')
                    model(MARKER)
                    kv.end_task()
                assert kv.runner.flush()
                assert (MARKER in json.dumps(platform.batches)) is full
                steps = [step for batch in platform.batches for step in batch['steps']]
                assert len(steps) == 3
                record = steps[1]['meta']['kyvvu.eval']
                assert len(record['policies']) == 1
                assert record['policies'][0]['violated'] is True
                assert record['action'] == 'warn'
                # Only values quoted by a violation may differ.
                for policy in record['policies']:
                    policy.pop('violation_details', None)
                evaluations.append(record)
            finally:
                kv.runner.stop()
    assert evaluations[0] == evaluations[1]


@pytest.mark.parametrize('destination', ['stdout', 'file'])
def test_local_trace_defaults_to_full(monkeypatch, tmp_path, capsys, destination):
    monkeypatch.delenv('KV_API_KEY', raising=False)
    monkeypatch.delenv('KV_LOG_PAYLOADS', raising=False)
    trace = tmp_path / 'trace.jsonl'
    options = {} if destination == 'stdout' else {'log_location': str(trace)}
    kv = Kyvvu(agent_id=AGENT_ID, policies=[], **options)

    @kv.step(kind='step.model')
    def model(prompt):
        return prompt

    try:
        kv.start_task(task_id='local-privacy')
        model(MARKER)
        kv.end_task()
        assert kv.runner.flush()
        assert kv.runner.settings.log_payloads == 'full'
        if destination == 'stdout':
            assert kv.runner.settings.effective_log_location == 'stdout'
            assert MARKER in capsys.readouterr().out
        else:
            assert MARKER in trace.read_text()
    finally:
        kv.runner.stop()


def test_task_error_privacy(monkeypatch, tmp_path):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        kv = Kyvvu(agent_id=AGENT_ID)
        try:
            kv.start_task(task_id='error-privacy')
            kv.error_task(error=ValueError(MARKER))
            assert kv.runner.flush()
            platform.assert_trace(full=False, kinds=['task.start', 'task.error'])
        finally:
            kv.runner.stop()


@pytest.mark.parametrize("explicit", [False, True])
def test_developer_step_name_survives_private_trace(monkeypatch, tmp_path, explicit):
    with TracePlatform() as platform:
        platform.configure(monkeypatch, tmp_path, False)
        kv = Kyvvu(agent_id=AGENT_ID)

        @kv.step(kind="step.model", **({"step_name": "developer_name"} if explicit else {}))
        def model(prompt):
            return prompt

        try:
            kv.start_task(task_id="names")
            model(MARKER)
            kv.add_step(kind="step.model", step_name=MARKER)
            kv.end_task()
            assert kv.runner.flush()
            steps = [step for batch in platform.batches for step in batch["steps"]]
            assert steps[1]["step_name"] == ("developer_name" if explicit else "model")
            assert steps[2]["step_name"] == "step.model"
        finally:
            kv.runner.stop()
