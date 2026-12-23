"""The public FrameworkAdapter contract used by third-party integrations."""

from __future__ import annotations

import ast
import inspect

import kyvvu
from kyvvu import Kyvvu


_METHOD_PARAMETERS = {
    "match": ("self", "context"),
    "emit_task_start": ("self", "context", "task_id", "properties"),
    "emit_task_end": ("self", "context", "task_id"),
    "emit_task_error": ("self", "context", "error", "task_id"),
    "build_properties": ("self", "matched", "context", "step_run_id"),
    "tool_is_declared": ("self", "name", "declarations"),
    "on_block": ("self", "task_id", "exc"),
    "build_step": ("self", "context", "input_data", "step_run_id"),
    "authorize_final_input": ("self", "step_run_id", "input_data", "context"),
    "emit_step": ("self", "context", "input_data", "step_run_id", "evaluate"),
    "record_step": ("self", "step_run_id", "output", "properties"),
    "resolve_root": ("self", "run_id", "parent_run_id", "opening_root"),
    "forget_root": ("self", "root"),
    "enter_tool": ("self", "name", "run_id"),
    "exit_tool": ("self", "run_id"),
    "task_is_open": ("self", "task_id"),
    "close_after_block": ("self", "task_id", "exc"),
    "safe_end_task": ("self", "task_id", "emit_fn"),
}


def _adapter_class() -> type:
    """Test subclassing behavior independently of the root re-export."""
    if hasattr(kyvvu, "FrameworkAdapter"):
        return kyvvu.FrameworkAdapter
    from kyvvu.integrations._base import FrameworkAdapter

    return FrameworkAdapter


def test_framework_adapter_subclass_methods_keep_their_public_signatures() -> None:
    """Subclass callbacks and helpers are stable, named and documented."""
    FrameworkAdapter = _adapter_class()

    actual = {
        name: tuple(inspect.signature(getattr(FrameworkAdapter, name)).parameters)
        for name in _METHOD_PARAMETERS
    }
    assert actual == _METHOD_PARAMETERS
    assert all(inspect.getdoc(getattr(FrameworkAdapter, name)) for name in _METHOD_PARAMETERS)


def test_framework_adapter_exposes_template_location_and_run_state() -> None:
    """An integration can select its package and inspect its own pending runs."""
    FrameworkAdapter = _adapter_class()

    adapter = FrameworkAdapter(Kyvvu(api_key="k", agent_id="agent-1"))
    assert FrameworkAdapter.template_package == "kyvvu.templates"
    assert adapter.pending_steps == {}
    assert adapter.owned_tasks == set()
    assert adapter.ended_tasks == set()


def test_framework_adapter_does_not_reach_into_private_client_state() -> None:
    """The adapter's client calls remain usable after it is split from framework code."""
    FrameworkAdapter = _adapter_class()

    tree = ast.parse(inspect.getsource(FrameworkAdapter))
    private_accesses = [
        f"line {node.lineno}: self.kv.{node.attr}"
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Attribute)
        and isinstance(node.value.value, ast.Name)
        and node.value.value.id == "self"
        and node.value.attr == "kv"
        and node.attr.startswith("_")
    ]
    assert private_accesses == []


def test_public_build_properties_hook_changes_the_emitted_step() -> None:
    """The base invokes a subclass's public hook before keeping a pending step."""
    FrameworkAdapter = _adapter_class()

    class CustomAdapter(FrameworkAdapter):
        def build_properties(
            self, matched: dict, context: dict, step_run_id: str
        ) -> dict:
            return {"hook": "public"}

    adapter = CustomAdapter(Kyvvu(api_key="k", agent_id="agent-1"))
    adapter.kv._active_tasks.add("task-1")
    adapter.emit_step(
        {"kind": "step.model", "name": "chat", "task_id": "task-1"},
        input_data=None,
        step_run_id="step-1",
        evaluate=False,
    )
    assert adapter.pending_steps["step-1"].properties == {"hook": "public", "call_id": "step-1"}
