"""Approval comes from a real checkpointed host interrupt and resume."""
import pytest
from kyvvu_integration_tests.approval import check_framework_approval


@pytest.mark.parametrize('approved', [False, True])
def test_native_approval(approved):
    check_framework_approval(graph=False, approved=approved)


@pytest.mark.parametrize('answer', [
    'yes', {'approved': True}, None, 1, True, False, {'kyvvu_approval': 'wrong', 'approved': True},
])
def test_other_resume_values_do_not_create_a_passed_gate(answer):
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from kyvvu_integration_tests.recovery import setup

    client, handler, sink = setup(False, approval=True)

    def approve(state):
        handler.approval('Approve?')
        return state

    builder = StateGraph(dict)
    builder.add_node('approval', approve)
    builder.add_edge(START, 'approval')
    builder.add_edge('approval', END)
    app = builder.compile(checkpointer=InMemorySaver())
    config = {'configurable': {'thread_id': 'invalid-answer'}, 'callbacks': [handler]}
    try:
        assert app.invoke({}, config).get('__interrupt__')
        if answer is None:
            # LangGraph treats None as the absence of an answer.
            assert app.invoke(None, config).get('__interrupt__')
        else:
            with pytest.raises(ValueError, match='approval answer'):
                app.invoke(Command(resume=answer), config)
        client.runner.flush()
        assert not any(step['kind'] == 'step.gate' and step.get('output', {}).get('decision') == 'pass'
                       for step in sink.steps)
    finally:
        client.runner.stop()
