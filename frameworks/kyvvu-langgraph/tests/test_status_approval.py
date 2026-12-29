"""Approval comes from a real checkpointed host interrupt and resume."""
import pytest
from kyvvu_integration_tests.approval import check_framework_approval


@pytest.mark.parametrize('approved', [False, True])
def test_native_approval(approved):
    check_framework_approval(graph=True, approved=approved)


def test_interrupt_records_a_pending_gate_before_the_answer():
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler, approval_answer
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from langchain_core.runnables import RunnableConfig
    from langchain_core.tools import tool

    client = Kyvvu(agent_id='pending', api_key='', policies=[], log_location='none')
    handler = KyvvuLangGraphHandler(client)
    recorded = []
    original = client.runner.record
    evaluate = client.runner._engine.evaluate

    def observe(action, context=None):
        recorded.append(action)
        return evaluate(action, context)

    client.runner._engine.evaluate = observe

    def record(action, context=None):
        recorded.append(action)
        return original(action, context)

    client.runner.record = record

    @tool
    def operation() -> str:
        """Perform the approved operation."""
        return "done"

    def approve(state, config: RunnableConfig):
        handler.approval('Proceed?')
        operation.invoke({}, config)
        return state

    builder = StateGraph(dict)
    builder.add_node('approval', approve)
    builder.add_edge(START, 'approval')
    builder.add_edge('approval', END)
    app = builder.compile(checkpointer=InMemorySaver())
    config = {'configurable': {'thread_id': 'pending-thread'}, 'callbacks': [handler]}
    try:
        paused = app.invoke({}, config)
        assert paused.get('__interrupt__')
        gates = [action for action in recorded if action.kind.value == 'step.gate']
        assert any(gate.step_name == 'approval' and gate.output is None for gate in gates)
        assert not any((gate.output or {}).get('decision') == 'pass' for gate in gates)
        app.invoke(Command(resume=approval_answer(paused['__interrupt__'][0].value, True)), config)
        gates = [action for action in recorded if action.kind.value == 'step.gate']
        # The resumed run continues the task, so the gate of the pause itself is settled after the answer.
        [passed] = [gate for gate in gates if (gate.output or {}).get('decision') == 'pass']
        action = next(action for action in recorded if action.kind.value == 'step.resource')
        assert passed.task_id == action.task_id
        assert passed.properties['approved_run_id'] == action.action_id
        assert len({gate.task_id for gate in gates}) == 1
    finally:
        client.runner.stop()


def test_native_interrupt_callbacks_do_not_record_a_human_denial():
    from kyvvu import Kyvvu
    from kyvvu_langgraph import KyvvuLangGraphHandler
    from langgraph.graph import StateGraph, START, END
    from langgraph.types import interrupt
    from langgraph.checkpoint.memory import InMemorySaver

    client = Kyvvu(agent_id='pending-callback', api_key='', policies=[], log_location='none')
    handler = KyvvuLangGraphHandler(client)
    observed = []
    record = client.runner.record
    evaluate = client.runner._engine.evaluate

    def observe_intent(action, context=None):
        observed.append(action)
        return evaluate(action, context)

    client.runner._engine.evaluate = observe_intent

    def observe(action, context=None):
        observed.append(action)
        return record(action, context)

    client.runner.record = observe

    def ask(state):
        interrupt('Proceed?')
        return state

    graph = StateGraph(dict)
    graph.add_node('ask', ask)
    graph.add_edge(START, 'ask')
    graph.add_edge('ask', END)
    application = graph.compile(checkpointer=InMemorySaver())
    try:
        result = application.invoke({}, {'configurable': {'thread_id': 'native-pending'}, 'callbacks': [handler]})
        assert result.get('__interrupt__')
        gates = [action for action in observed if action.kind.value == 'step.gate']
        assert gates
        assert not any((gate.output or {}).get('decision') for gate in gates)
    finally:
        client.runner.stop()
