"""Test double-flush guard — on_agent_finish + on_chain_end → end_task once."""
from __future__ import annotations
from .conftest import run_id

from langchain_core.agents import AgentFinish
from kyvvu_engine.schemas import Action, EvalResult


def test_agent_finish_then_chain_end_flushes_once(handler):
    run = run_id()
    handler.on_chain_start(
        serialized={"name": "Agent"}, inputs={},
        run_id=run, parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    finish = AgentFinish(return_values={"output": "42"}, log="")
    handler.on_agent_finish(finish=finish, run_id=run, parent_run_id=None)
    handler.on_chain_end(outputs={"output": "42"}, run_id=run, parent_run_id=None)

    assert handler.kv.runner.end_task.call_count == 1
