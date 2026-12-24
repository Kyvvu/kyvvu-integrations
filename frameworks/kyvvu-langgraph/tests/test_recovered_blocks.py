"""Drive the real host and engine for approval and recovery regressions."""
from contextlib import suppress

from kyvvu import KyvvuBlockedError
from kyvvu_integration_tests.recovery import check_fallback_block, check_scoped_approval, check_toolnode_block
import pytest
from kyvvu_integration_tests.recovery import (
    ANSWER, GATE_SITUATIONS, REPEATED_CALL_IDS, USER_INPUT, State, check_changed_approval, check_gate_example,
    check_repeated_call_id, setup,
)
from kyvvu_langgraph import KyvvuLangGraphHandler
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, ToolRuntime
from langgraph.types import RetryPolicy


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


@pytest.mark.parametrize(("plan", "paid"), REPEATED_CALL_IDS.values(), ids=REPEATED_CALL_IDS)
def test_an_approval_does_not_cover_other_arguments_with_the_same_call_id(plan, paid):
    assert check_repeated_call_id(True, plan)[0] == paid.split()


def test_an_approval_covers_a_retry_of_the_node():
    """LangGraph injects another runtime object in each attempt."""
    kv, handler, _ = setup(True, approval=True, approval_window=None)
    paid = []

    @tool
    def pay(to: str, runtime: ToolRuntime) -> None:
        """Fail once."""
        paid.append(to)
        if len(paid) == 1:
            raise RuntimeError("no connection")

    def approve(state: MessagesState) -> None:
        kv.add_step("step.gate", "gate", output={"decision": "pass"}, properties={
            "kind": "human", "approves": "call-1",
        })

    graph = StateGraph(MessagesState).add_node("approve", approve).add_edge(START, "approve")
    graph.add_node(ToolNode([pay], handle_tool_errors=False), retry_policy=RetryPolicy(
        initial_interval=0, jitter=False, retry_on=RuntimeError,
    ))
    call = {"type": "tool_call", "id": "call-1", "name": "pay", "args": {"to": "alice"}}
    try:
        graph.add_edge("approve", "tools").compile().invoke(
            {"messages": [AIMessage("", tool_calls=[call])]}, {"callbacks": [handler]},
        )
        assert paid == ["alice", "alice"]
    finally:
        kv.runner.stop()
