"""Drive the real host and engine for approval and recovery regressions."""
from contextlib import suppress

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu_integration_tests.recovery import (
    ANSWER, GATE_SITUATIONS, USER_INPUT, check_fallback_block, check_gate_example, check_scoped_approval, setup,
)
import pytest
from kyvvu_integration_tests.recovery import check_changed_approval
from kyvvu_langchain import KyvvuLangChainHandler
from langchain_core.runnables import RunnableConfig, RunnableLambda
from langchain_core.tools import tool
from pydantic import BaseModel, field_validator


def test_two_approvals_in_one_checkpointed_node():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(False, fresh_handler=False)


def test_pending_approval_resumed_with_fresh_handler():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(False, fresh_handler=True)


def test_scoped_approval():
    check_scoped_approval(False)


def test_replayed_approval_stays_bound_to_one_call():
    check_scoped_approval(False, replay=True)


def test_recovered_block():
    check_fallback_block(False)


def test_recovered_gate_block():
    from kyvvu_integration_tests.recovery import check_recovered_gate_block

    check_recovered_gate_block(False)


def test_sibling_cannot_consume_approval():
    from kyvvu_integration_tests.recovery import check_sibling_cannot_consume_approval

    check_sibling_cannot_consume_approval(False)


@pytest.mark.parametrize("change", ["both", "name", "question", "call", "native"])
@pytest.mark.parametrize("fresh_handler", [False, True])
def test_checkpoint_answer_is_bound_to_original_request(change, fresh_handler):
    check_changed_approval(False, change=change, fresh_handler=fresh_handler)


@pytest.mark.parametrize("situation", GATE_SITUATIONS)
def test_an_agent_continues_after_a_gate_block(situation):
    handlers = []

    def run(kv, plan):
        def agent(_: None, config: RunnableConfig) -> None:
            for step in plan:
                with suppress(KyvvuBlockedError):
                    step() if step.__name__ == "pass_gate" else tool(step).invoke({}, config)

        handlers.append(KyvvuLangChainHandler(kv))
        RunnableLambda(agent).invoke(None, {"callbacks": handlers})

    steps = check_gate_example(run, situation, before=[USER_INPUT], after=[ANSWER])
    hard = situation == "other policy"
    assert handlers[0].is_blocked == hard
    assert (steps[0]["step_name"], steps[-1]["step_name"]) == ("chain", "task.error" if hard else "chain")


@pytest.mark.parametrize("target", [
    {"target_kinds": ["step.resource"]}, {"target_kinds": ["step.message"], "target_verb": "GET"},
    {"target_kinds": ["step.message"], "target_verb": "POST"},
], ids=["tool", "user input", "final answer"])
def test_a_gate_block_that_ends_the_run_is_reported(target):
    kv = Kyvvu(api_key="", agent_id="gate", log_location="none", policies=[{
        "name": "gate", "rule_type": "step_requires_gate", "params": target,
        "severity": "critical", "enforcement_point": "step_execution",
    }])
    handler = KyvvuLangChainHandler(kv)

    @tool
    def send_email() -> None:
        """Send an email."""

    try:
        with pytest.raises(KyvvuBlockedError) as raised:
            RunnableLambda(lambda _, config: send_email.invoke({}, config)).invoke(None, {"callbacks": [handler]})
        assert handler.blocked_exception is raised.value
        assert not kv.active_task_ids
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("window", [None, 1], ids=["model arguments", "validated arguments"])
def test_a_blocked_call_id_stays_refused_after_the_gate(window):
    """With a window, a step recorded during validation makes the gate too old for the final check."""
    kv, handler, sink = setup(False, approval=True, approval_window=window)
    ran, blocks, reported = [], [], []

    class Arguments(BaseModel):
        recipient: str

        @field_validator("recipient")
        @classmethod
        def record_a_step(cls, value: str) -> str:
            if not blocks:
                kv.add_step("step.gate", "other", output={"decision": "deny"})
            return value

    @tool(args_schema=Arguments)
    def send_email(recipient: str) -> None:
        """Send an email."""
        ran.append(recipient)

    def agent(_: None, config: RunnableConfig) -> None:
        call = {"type": "tool_call", "name": "send_email", "args": {"recipient": "a"}, "id": "call-1"}
        for _ in range(3):
            if window or blocks:
                kv.add_step("step.gate", "gate", output={"decision": "pass"}, properties={
                    "kind": "human", "approves": "call-1",
                })
            with pytest.raises(KyvvuBlockedError) as blocked:
                send_email.invoke(call, config)
            blocks.append(blocked.value)
            reported.append(handler.is_blocked)

    try:
        with pytest.raises(KyvvuBlockedError, match="call_id reuse refused") as raised:
            RunnableLambda(agent).invoke(None, {"callbacks": [handler]})
        assert raised.value is handler.blocked_exception is blocks[1]
        assert ran == []
        assert reported == [False, True, True]
        assert sink.steps[-1]["kind"] == "task.error"
        with pytest.raises(ZeroDivisionError):
            RunnableLambda(lambda _: 1 / 0).invoke(None, {"callbacks": [handler]})
        assert not handler.is_blocked
    finally:
        kv.runner.stop()
