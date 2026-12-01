"""A root graph run records its checkpointer thread on task.start.

A resumed run (``Command(resume=...)``) is a new task in 1.0; the shared
``thread_id`` is what relates it to the interrupted one until the trace format
links them itself.
"""
from __future__ import annotations

from typing import Any

from .conftest import run_id


def _task_start(handler: Any) -> Any:
    starts = [
        call.args[0] for call in handler.kv.runner.record.call_args_list
        if call.args[0].kind.value == "task.start"
    ]
    assert len(starts) == 1
    return starts[0]


def test_root_task_start_carries_thread_id(handler: Any) -> None:
    handler.on_chain_start(
        serialized={"name": "Graph"}, inputs={}, run_id=run_id(), parent_run_id=None,
        metadata={"thread_id": "thread-7", "checkpoint_ns": "", "ls_integration": "langgraph"},
    )
    assert _task_start(handler).properties["langgraph"] == {"thread_id": "thread-7"}
    assert handler._thread_for_root == {}


def test_root_task_start_without_a_thread_has_no_langgraph_properties(handler: Any) -> None:
    handler.on_chain_start(
        serialized={"name": "Graph"}, inputs={}, run_id=run_id(), parent_run_id=None,
    )
    assert "langgraph" not in _task_start(handler).properties


def test_nested_chain_metadata_does_not_open_or_tag_a_task(handler: Any) -> None:
    root = run_id()
    handler.on_chain_start(
        serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None,
    )
    handler.on_chain_start(
        serialized={"name": "node"}, inputs={}, run_id=run_id(), parent_run_id=root,
        metadata={"thread_id": "thread-7", "checkpoint_ns": "node:1"},
    )
    assert "langgraph" not in _task_start(handler).properties
