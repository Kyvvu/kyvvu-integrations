"""Test on_chain_error at root triggers task.error and flushes."""
from __future__ import annotations
from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_chain_error_at_root_emits_task_error(handler):
    run = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_chain_error(error=RuntimeError("crash"), run_id=run, parent_run_id=None)
    handler.kv.runner.end_task.assert_called_once()
