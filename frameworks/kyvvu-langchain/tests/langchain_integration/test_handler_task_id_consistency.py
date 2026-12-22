"""Test that all Behaviors in a single agent invocation share one task_id.

Bug: task.start used a random UUID from kv.start_task() while intermediate
steps used the LangChain run_id from _resolve_root(). After the fix,
on_chain_start passes str(run_id) as task_id to _emit_task_start, so
all Behaviors carry the same task_id.
"""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult
from langchain_core.outputs import LLMResult, Generation


def test_all_behaviors_share_root_task_id(handler):
    """chain_start → llm_start → llm_end → chain_end: all carry same task_id."""
    root = run_id()
    llm_run = run_id()

    # 1. on_chain_start (top-level)
    handler.on_chain_start(
        serialized={"name": "AgentExecutor"},
        inputs={"input": "2+2"},
        run_id=root,
        parent_run_id=None,
    )

    # Reset mock to track step-level calls separately
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    # 2. on_llm_start (nested under root)
    handler.on_llm_start(
        serialized={"name": "gpt-4o"},
        prompts=["What is 2+2?"],
        run_id=llm_run,
        parent_run_id=root,
    )

    # 3. on_llm_end
    handler.on_llm_end(
        response=LLMResult(generations=[[Generation(text="4")]]),
        run_id=llm_run,
        parent_run_id=root,
    )

    # 4. on_chain_end
    handler.on_chain_end(
        outputs={"output": "4"},
        run_id=root,
        parent_run_id=None,
    )

    # Collect all task_ids from evaluate and record calls
    task_ids = set()
    for call in handler.kv.runner.evaluate.call_args_list:
        behavior = call[0][0]
        task_ids.add(behavior.task_id)
    for call in handler.kv.runner.record.call_args_list:
        behavior = call[0][0]
        task_ids.add(behavior.task_id)

    # All should be str(root)
    assert task_ids == {str(root)}, (
        f"Expected all task_ids to be {str(root)!r}, got {task_ids}"
    )

    # end_task should be called with str(root)
    handler.kv.runner.end_task.assert_called_once_with(str(root))


def test_task_start_uses_langchain_run_id(handler):
    """task.start Behavior carries the LangChain root run_id, not a random UUID."""
    root = run_id()

    handler.on_chain_start(
        serialized={"name": "Agent"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )

    # The first evaluate call is for task.start
    task_start_behavior = handler.kv.runner.evaluate.call_args_list[0][0][0]
    assert task_start_behavior.task_id == str(root)
