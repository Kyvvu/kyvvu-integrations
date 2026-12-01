"""The root chain evaluates one outbound response before its task closes."""
from __future__ import annotations

from unittest.mock import patch
from uuid import uuid4

import pytest

from langchain_core.agents import AgentFinish
from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine import KyvvuSettings


_FORBIDDEN_RESPONSE_POLICY = {
    "name": "Block forbidden outbound response text",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {"condition": {
        "rule_type": "all_of",
        "params": {"conditions": [
            {"rule_type": "current_is", "params": {
                "kind": "step.message", "verb": "POST",
            }},
            {"rule_type": "field_matches_regex",
                "params": {"field": "input.outputs.output", "pattern": "LEAKME"},
            },
        ]},
    }},
    "severity": "critical",
    "enabled": True,
}


def _governed_handler() -> KyvvuLangChainHandler:
    kv = Kyvvu(
        agent_id="agent-001",
        settings=KyvvuSettings(
            policies=[_FORBIDDEN_RESPONSE_POLICY],
            log_location="none",
            sweep_enabled=False,
        ),
    )
    return KyvvuLangChainHandler(kv)


def _outbound_evaluations(handler: KyvvuLangChainHandler):
    return [
        call.args[0]
        for call in handler.kv.runner.evaluate.call_args_list
        if call.args[0].kind.value == "step.message"
        and call.args[0].verb.value == "POST"
    ]


def _outbound_records(handler: KyvvuLangChainHandler):
    return [
        call.args[0]
        for call in handler.kv.runner.record.call_args_list
        if call.args[0].kind.value == "step.message"
        and call.args[0].verb.value == "POST"
    ]


def test_agent_finish_response_is_blocked_by_outbound_content_policy() -> None:
    direct_handler = _governed_handler()
    direct_root = uuid4()
    direct_handler.on_chain_start(
        serialized={"name": "AgentExecutor"}, inputs={"input": "hello"}, run_id=direct_root,
    )
    with pytest.raises(KyvvuBlockedError):
        direct_handler.on_chain_end(outputs={"output": "TOPSECRET LEAKME"}, run_id=direct_root)

    handler = _governed_handler()
    root = uuid4()
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"}, inputs={"input": "hello"}, run_id=root,
    )

    response = {"output": "TOPSECRET LEAKME"}
    handler.on_agent_finish(
        finish=AgentFinish(return_values=response, log=""), run_id=root,
    )
    with pytest.raises(KyvvuBlockedError):
        handler.on_chain_end(outputs=response, run_id=root)

    assert str(root) not in handler.kv._active_tasks


def test_nested_agent_finish_leaves_outer_response_to_be_evaluated() -> None:
    handler = _governed_handler()
    outer, inner = uuid4(), uuid4()
    handler.on_chain_start(
        serialized={"name": "OuterChain"}, inputs={}, run_id=outer,
    )
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"}, inputs={},
        run_id=inner, parent_run_id=outer,
    )
    runner = handler.kv.runner
    with (
        patch.object(runner, "evaluate", wraps=runner.evaluate),
        patch.object(runner, "record", wraps=runner.record),
    ):
        handler.on_agent_finish(
            finish=AgentFinish(return_values={"output": "safe"}, log=""),
            run_id=inner, parent_run_id=outer,
        )

        assert str(outer) in handler.kv._active_tasks
        assert _outbound_evaluations(handler) == []
        assert _outbound_records(handler) == []

        handler.on_chain_end(outputs={"output": "safe"}, run_id=inner, parent_run_id=outer)
        assert str(outer) in handler.kv._active_tasks
        assert _outbound_evaluations(handler) == []
        assert _outbound_records(handler) == []

        with pytest.raises(KyvvuBlockedError) as blocked:
            handler.on_chain_end(outputs={"output": "LEAKME"}, run_id=outer)
        outbound = _outbound_evaluations(handler)
        assert len(outbound) == 1
        assert outbound[0].task_id == str(outer)
        assert outbound[0].input == {"outputs": {"output": "LEAKME"}}
        # The engine recorded the blocked message inside evaluate() (D1); the
        # handler does not record it a second time.
        assert blocked.value.result.recorded_seq is not None
        assert _outbound_records(handler) == []
    assert str(outer) not in handler.kv._active_tasks


@pytest.mark.parametrize("finish_first", [True, False], ids=["finish-first", "chain-end-first"])
def test_root_run_evaluates_one_outbound_message_with_its_response(handler, finish_first):
    root = uuid4()
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"}, inputs={}, run_id=root,
    )
    response = {"output": "final answer", "other": "metadata"}
    finish = AgentFinish(return_values=response, log="")
    handler.kv.runner.reset_mock()

    if finish_first:
        handler.on_agent_finish(finish=finish, run_id=root)
        assert str(root) in handler.kv._active_tasks
        assert _outbound_evaluations(handler) == []
        assert _outbound_records(handler) == []
        handler.kv.runner.end_task.assert_not_called()
        handler.on_chain_end(outputs=response, run_id=root)
    else:
        handler.on_chain_end(outputs=response, run_id=root)
        handler.on_agent_finish(finish=finish, run_id=root)

    outbound = _outbound_evaluations(handler)
    assert len(outbound) == 1
    assert outbound[0].task_id == str(root)
    assert outbound[0].input == {"outputs": response}
    assert outbound[0].output is None
    recorded = _outbound_records(handler)
    assert len(recorded) == 1
    assert recorded[0].input == {"outputs": response}
    handler.kv.runner.end_task.assert_called_once_with(str(root))
