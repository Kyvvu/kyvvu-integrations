"""Approval comes from a real checkpointed host interrupt and resume."""
import pytest
from kyvvu_integration_tests.approval import check_framework_approval


@pytest.mark.parametrize('approved', [False, True])
def test_native_approval(approved):
    check_framework_approval(graph=False, approved=approved)


@pytest.mark.parametrize('answer', ['yes', {'approved': True}, None, 1])
def test_other_resume_values_do_not_create_a_passed_gate(answer, monkeypatch):
    from kyvvu import Kyvvu
    from kyvvu_langchain import KyvvuLangChainHandler

    client = Kyvvu(agent_id='invalid-approval', api_key='', policies=[], log_location='none')
    gates = []
    record = client.runner.record

    def observe(behavior, context=None):
        if behavior.kind.value == 'step.gate':
            gates.append(behavior)
        return record(behavior, context)

    monkeypatch.setattr(client.runner, 'record', observe)
    monkeypatch.setattr('langgraph.types.interrupt', lambda _: answer)
    try:
        client.start_task()
        with pytest.raises(ValueError, match='boolean resume'):
            KyvvuLangChainHandler(client).approval('Approve?')
        client.end_task()
        assert not gates
    finally:
        client.runner.stop()
