"""Verify GraphInterrupt produces step.gate, not task.error."""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_graph_interrupt_emits_step_gate(handler) -> None:  # type: ignore[no-untyped-def]
    """GraphInterrupt flowing through on_chain_error produces step.gate."""
    from langgraph.errors import GraphInterrupt  # type: ignore[import-untyped]  # stub

    root = run_id()

    handler.on_chain_start(
        serialized={"name": "HITLGraph"},
        inputs={"input": "needs approval"},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # Simulate GraphInterrupt
    handler.on_chain_error(
        error=GraphInterrupt("Human approval required"),
        run_id=root,
        parent_run_id=None,
    )

    # Should have evaluated a step.gate behavior
    handler.kv.runner.evaluate.assert_called_once()
    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.gate"
    assert behavior.step_name == "interrupt"
    assert behavior.properties["kind"] == "human"
    assert behavior.output is None


def test_graph_interrupt_does_not_emit_task_error(handler) -> None:  # type: ignore[no-untyped-def]
    """GraphInterrupt should NOT close the task with task.error."""
    from langgraph.errors import GraphInterrupt  # type: ignore[import-untyped]  # stub

    root = run_id()

    handler.on_chain_start(
        serialized={"name": "HITLGraph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chain_error(
        error=GraphInterrupt("pause"),
        run_id=root,
        parent_run_id=None,
    )

    # Verify no task.error was emitted (task_error goes through error_task)
    for call in handler.kv.runner.evaluate.call_args_list:
        behavior = call[0][0]
        assert behavior.kind.value != "task.error"


def test_non_interrupt_error_still_emits_task_error(handler) -> None:  # type: ignore[no-untyped-def]
    """Regular exceptions still produce task.error via parent handler."""
    root = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )

    # Regular error should go through parent's on_chain_error → task.error
    handler.on_chain_error(
        error=ValueError("something broke"),
        run_id=root,
        parent_run_id=None,
    )

    # Task should be in _ended set (parent flushed it)
    assert str(root) in handler.ended_tasks


def test_interrupt_records_step(handler) -> None:  # type: ignore[no-untyped-def]
    """GraphInterrupt gate step is recorded (not just evaluated)."""
    from langgraph.errors import GraphInterrupt  # type: ignore[import-untyped]  # stub

    root = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chain_error(
        error=GraphInterrupt("approval needed"),
        run_id=root,
        parent_run_id=None,
    )

    # Both evaluate (pre) and record (post) should be called
    handler.kv.runner.evaluate.assert_called_once()
    handler.kv.runner.record.assert_called_once()
    recorded = handler.kv.runner.record.call_args[0][0]
    assert recorded.output["status"] == "interrupted"
    assert recorded.output["decision"] == "deny"
    assert recorded.properties["kind"] == "human"
