"""Extracted handlers preserve task, step, error, and interrupt callbacks."""

from __future__ import annotations

import importlib
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu.exceptions import PolicyLoadError
from kyvvu_engine.schemas import Action, EvalResult

HANDLERS = ("KyvvuLangGraphHandler",)


def _handler(handler_name: str) -> tuple[object, MagicMock]:
    handler_type = getattr(importlib.import_module("kyvvu_langgraph"), handler_name)
    client = Kyvvu(
        api_key="KvKey-test", api_url="http://test", agent_key="agent",
        agent_id="agent-1", read_only_tools=["get_invoice"],
    )
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    client._runner = runner
    return handler_type(client), runner


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_blocked_tool_propagates_and_error_callback_closes_its_task(handler_name: str) -> None:
    handler, runner = _handler(handler_name)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    blocked = KyvvuBlockedError(EvalResult(action=Action.block, risk_score=1.0), step_name="danger")

    def evaluate(behavior: object, context: object) -> EvalResult:
        if behavior.step_name == "danger":
            raise blocked
        return EvalResult(action=Action.allow, risk_score=0.0)

    runner.evaluate.side_effect = evaluate
    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start(
            serialized={"name": "danger"}, input_str="sensitive input",
            run_id=uuid4(), parent_run_id=root,
        )
    assert any(call.args[0].kind.value == "step.resource" for call in runner.evaluate.call_args_list)

    handler.on_chain_error(blocked, run_id=root)
    assert any(call.args[0].kind.value == "task.error" for call in runner.record.call_args_list)
    runner.end_task.assert_called_once_with(str(root))


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_regular_chain_error_records_task_error_and_flushes_once(handler_name: str) -> None:
    handler, runner = _handler(handler_name)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    handler.on_chain_error(RuntimeError("failed"), run_id=root)

    assert any(call.args[0].kind.value == "task.error" for call in runner.record.call_args_list)
    runner.end_task.assert_called_once_with(str(root))


@pytest.mark.parametrize("handler_name", HANDLERS)
@pytest.mark.parametrize("error_type", [PolicyLoadError, RuntimeError])
def test_tool_preflight_failure_is_recorded_and_propagated(
    handler_name: str, error_type: type[Exception],
) -> None:
    handler, runner = _handler(handler_name)
    root = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    runner.evaluate.reset_mock()
    runner.record.reset_mock()
    failure = error_type("policy evaluation failed")
    runner.evaluate.side_effect = failure

    with pytest.raises(error_type) as raised:
        handler.on_tool_start(
            serialized={"name": "get_invoice"}, input_str="INV-42",
            run_id=uuid4(), parent_run_id=root,
        )

    assert raised.value is failure
    runner.evaluate.assert_called_once()
    runner.record.assert_called_once()
    recorded = runner.record.call_args.args[0]
    assert recorded.kind.value == "step.resource"
    assert recorded.output == {
        "status": "failed", "error": str(failure),
        "error_type": error_type.__name__,
    }


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_tool_callbacks_keep_metadata_and_root_task_identity(handler_name: str) -> None:
    handler, runner = _handler(handler_name)
    root = uuid4()
    tool = uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    runner.reset_mock()
    handler.on_tool_start(
        serialized={"name": "get_invoice"}, input_str="INV-42",
        run_id=tool, parent_run_id=root,
        metadata={"kyvvu": {"data": {"classification": "financial"}}},
    )

    evaluated = runner.evaluate.call_args.args[0]
    assert evaluated.kind.value == "step.resource"
    assert evaluated.task_id == str(root)
    assert evaluated.properties["data"]["classification"] == "financial"
    assert evaluated.properties["target"]["resource_type"] == "tool"

    handler.on_tool_end("invoice details", run_id=tool, parent_run_id=root)
    assert any(call.args[0].kind.value == "step.resource" for call in runner.record.call_args_list)
    handler.on_chain_end({"output": "done"}, run_id=root)
    runner.end_task.assert_called_once_with(str(root))


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_nested_model_callback_uses_the_root_task(handler_name: str) -> None:
    handler, runner = _handler(handler_name)
    root, child, model = uuid4(), uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    handler.on_chain_start({"name": "Sequence"}, {}, run_id=child, parent_run_id=root)
    runner.evaluate.reset_mock()

    handler.on_llm_start(
        serialized={"name": "model"}, prompts=["question"],
        run_id=model, parent_run_id=child,
    )

    runner.evaluate.assert_called_once()
    behavior = runner.evaluate.call_args.args[0]
    assert behavior.kind.value == "step.model"
    assert behavior.task_id == str(root)


@pytest.mark.parametrize("handler_name", HANDLERS)
def test_closed_root_rejects_late_model_callback(handler_name: str) -> None:
    handler, runner = _handler(handler_name)
    root, child = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    handler.on_chain_start({"name": "Sequence"}, {}, run_id=child, parent_run_id=root)
    handler.on_chain_end({}, run_id=root)
    runner.evaluate.reset_mock()

    with pytest.raises(KyvvuConfigError, match="open task"):
        handler.on_llm_start(
            serialized={"name": "model"}, prompts=["late"],
            run_id=uuid4(), parent_run_id=child,
        )
    runner.evaluate.assert_not_called()


def test_langgraph_interrupt_records_a_gate_without_turning_it_into_task_error() -> None:
    from langgraph.errors import GraphInterrupt

    handler, runner = _handler("KyvvuLangGraphHandler")
    root = uuid4()
    handler.on_chain_start({"name": "Graph"}, {}, run_id=root)
    runner.reset_mock()
    handler.on_chain_error(GraphInterrupt("approval required"), run_id=root)

    evaluated = [call.args[0] for call in runner.evaluate.call_args_list]
    recorded = [call.args[0] for call in runner.record.call_args_list]
    assert [step.kind.value for step in evaluated] == ["step.gate"]
    assert [step.kind.value for step in recorded] == ["step.gate"]
    assert recorded[0].properties["kind"] == "human"
    assert recorded[0].output["decision"] == "deny"
    runner.end_task.assert_not_called()
