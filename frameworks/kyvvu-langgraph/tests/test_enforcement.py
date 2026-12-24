"""Inherited enforcement must hold in the LangGraph handler too."""
import pytest
from kyvvu import KyvvuConfigError, core
from kyvvu_integration_tests.enforcement import check_validator, check_parallel_approval
from kyvvu_integration_tests.recovery import State, check_fallback_block, check_toolnode_block, setup
from langgraph.graph import START, StateGraph


@pytest.mark.parametrize('async_call', [False, True])
def test_final_arguments(async_call):
    check_validator(True, async_call)


@pytest.mark.parametrize('mode', ['parallel', 'send', 'subgraph', 'sequential', 'interleaved',
                                  'nested', 'parallel-valid', 'send-valid', 'subgraph-valid'])
def test_bound_approval(mode):
    check_parallel_approval(True, mode)


def test_recovered_block():
    check_fallback_block(True)
    check_toolnode_block()


@pytest.mark.parametrize('model_ids', [False, True])
def test_parallel_children_have_distinct_call_ids(model_ids):
    from kyvvu_integration_tests.enforcement import check_parallel_call_ids
    check_parallel_call_ids(True, model_ids)


@pytest.mark.parametrize('async_call', [False, True])
def test_oversized_final_arguments(async_call):
    check_validator(True, async_call, oversized=True)


def test_validated_approval_window():
    from kyvvu_integration_tests.enforcement import check_validated_approval_window
    check_validated_approval_window(True)


@pytest.mark.parametrize('window', [None, 1])
def test_parallel_approval_with_overlapping_validation(window):
    from kyvvu import KyvvuBlockedError

    def run():
        check_parallel_approval(
            True, 'parallel-valid', synchronize_validation=True, approval_window=window,
        )

    if window is None:
        run()
    else:
        # The window counts all task history, including sibling open intents.
        with pytest.raises(KyvvuBlockedError, match='resource approval'):
            run()


@pytest.mark.parametrize('remembered', [100, 0])
def test_a_run_whose_task_was_evicted_withholds_its_answer(monkeypatch, remembered):
    monkeypatch.setattr(core, '_CLOSED_TASK_LIMIT', remembered)
    kv, handler, sink = setup(graph=True)
    graph = StateGraph(State).add_node('node', lambda state: kv.runner.sweep_stale_tasks(-1) and None)
    app = graph.add_edge(START, 'node').compile()
    with pytest.raises(KyvvuConfigError, match='its answer is withheld'):
        app.invoke({'value': 'go'}, {'callbacks': [handler]})
    assert [step['kind'] for step in sink.steps] == ['task.start', 'step.message', 'task.idle']
