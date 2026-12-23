"""Drive the real host and engine for approval and recovery regressions."""
from contextlib import suppress

from kyvvu import KyvvuBlockedError
from kyvvu_integration_tests.recovery import check_fallback_block, check_scoped_approval, check_toolnode_block
import pytest
from kyvvu_integration_tests.recovery import (
    ANSWER, GATE_SITUATIONS, USER_INPUT, State, check_changed_approval, check_gate_example,
)
from kyvvu_langgraph import KyvvuLangGraphHandler
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import START, StateGraph


def test_scoped_approval():
    check_scoped_approval(True)


def test_replayed_approval_stays_bound_to_one_call():
    check_scoped_approval(True, replay=True)


def test_recovered_block():
    check_fallback_block(True)


def test_toolnode_recovered_block():
    check_toolnode_block()


def test_recovered_gate_block():
    from kyvvu_integration_tests.recovery import check_recovered_gate_block

    check_recovered_gate_block(True)


def test_sibling_cannot_consume_approval():
    from kyvvu_integration_tests.recovery import check_sibling_cannot_consume_approval

    check_sibling_cannot_consume_approval(True)


def test_two_approvals_in_one_checkpointed_node():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(True, fresh_handler=False)


def test_pending_approval_resumed_with_fresh_handler():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(True, fresh_handler=True)


@pytest.mark.parametrize("change", ["both", "name", "question", "call", "native"])
@pytest.mark.parametrize("fresh_handler", [False, True])
def test_checkpoint_answer_is_bound_to_original_request(change, fresh_handler):
    check_changed_approval(True, change=change, fresh_handler=fresh_handler)


@pytest.mark.parametrize("situation", GATE_SITUATIONS)
def test_an_agent_continues_after_a_gate_block(situation):
    handlers = []

    def run(kv, plan):
        def agent(state: State, config: RunnableConfig) -> State:
            for step in plan:
                with suppress(KyvvuBlockedError):
                    step() if step.__name__ == "pass_gate" else tool(step).invoke({}, config)
            return state

        handlers.append(KyvvuLangGraphHandler(kv))
        graph = StateGraph(State).add_node("agent", agent).add_edge(START, "agent").compile()
        graph.invoke({"value": "go"}, {"callbacks": handlers})

    steps = check_gate_example(run, situation, before=[USER_INPUT], after=[ANSWER])
    hard = situation == "other policy"
    assert handlers[0].is_blocked == hard
    assert (steps[0]["step_name"], steps[-1]["step_name"]) == ("chain", "task.error" if hard else "chain")
