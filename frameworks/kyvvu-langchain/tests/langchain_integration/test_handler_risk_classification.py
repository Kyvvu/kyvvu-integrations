"""Test risk_classification is passed through to EvalContext."""
from __future__ import annotations
from .conftest import run_id


def test_risk_classification_in_eval_context(handler):
    """Kyvvu instance was constructed with risk_classification='high'."""
    run = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    # The task start goes through kv.start_task which builds EvalContext
    # with risk_classification from the Kyvvu instance.
    eval_ctx = handler.kv.runner.evaluate.call_args[0][1]
    assert eval_ctx.risk_classification == "high"
