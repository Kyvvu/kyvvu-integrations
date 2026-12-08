"""Blocked steps and the audit trail (blocked-step auditing, D1).

The engine records a blocked step itself inside ``runner.evaluate()`` before it
raises ``KyvvuBlockedError``. These tests use a mock runner, so they check the
other half: the decorator integration surfaces never record the blocked step a second time (the
engine would refuse the duplicate), still raise, and leave the task open:
- FrameworkAdapter.emit_step() (via LangChain handler)
- KyvvuLangGraphHandler.emit_step()
- Kyvvu.add_step()

``tests/test_block_recorded_once.py`` checks with a real runner that the
blocked step appears exactly once in the exported trace.
"""
from __future__ import annotations

import sys
from types import ModuleType
from unittest.mock import MagicMock

import pytest

from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.schemas import Action, EvalResult


@pytest.fixture(autouse=True)
def _clear_task_context() -> None:
    """Reset the task context var before and after every test."""
    _current_task_id.set(None)
    yield  # type: ignore[misc]  # pytest fixture yield
    _current_task_id.set(None)


def _make_blocked_error() -> KyvvuBlockedError:
    result = EvalResult(action=Action.block, risk_score=1.0)
    return KyvvuBlockedError(result, step_name="blocked_step")


def _make_kyvvu_with_mock_runner() -> object:
    """Create a Kyvvu instance with a mock runner (evaluate allows by default)."""
    from kyvvu import Kyvvu

    kv = Kyvvu(
        api_key="KvKey-test",
        api_url="http://test",
        agent_key="test-agent",
        agent_id="agent-test-001",
        risk_classification="high",
    )
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    # The handler-level tests below drive emit_step directly with these ids;
    # a step is only accepted into a task this client has open.
    kv._active_tasks.update({"task-001", "task-flush-001", "task-lg-flush"})
    return kv


def _ensure_langgraph_stubs() -> None:
    """Inject minimal LangGraph stubs if not installed."""
    lg = sys.modules.get("langgraph")
    if lg is not None and hasattr(getattr(lg, "errors", None), "GraphInterrupt"):
        return
    lg = ModuleType("langgraph")
    lg_errors = ModuleType("langgraph.errors")

    class GraphInterrupt(Exception):
        pass

    lg_errors.GraphInterrupt = GraphInterrupt  # type: ignore[attr-defined]
    lg.errors = lg_errors  # type: ignore[attr-defined]
    sys.modules["langgraph"] = lg
    sys.modules["langgraph.errors"] = lg_errors


_ensure_langgraph_stubs()


def _make_langchain_handler() -> object:
    """Create a KyvvuLangChainHandler wired to a mock runner."""
    from kyvvu_langchain import KyvvuLangChainHandler

    kv = _make_kyvvu_with_mock_runner()
    return KyvvuLangChainHandler(kv)  # type: ignore[arg-type]


def _make_langgraph_handler() -> object:
    """Create a KyvvuLangGraphHandler wired to a mock runner."""
    import kyvvu_langgraph.langgraph as _lg_mod

    if _lg_mod._GRAPH_INTERRUPT_CLS is None:
        from langgraph.errors import GraphInterrupt  # type: ignore[import-untyped]
        _lg_mod._GRAPH_INTERRUPT_CLS = GraphInterrupt

    from kyvvu_langgraph import KyvvuLangGraphHandler

    kv = _make_kyvvu_with_mock_runner()
    return KyvvuLangGraphHandler(kv)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# Fix 1: _base.py _emit_step (tested via LangChain handler)
# ---------------------------------------------------------------------------


def test_base_emit_step_does_not_record_the_blocked_step() -> None:
    """LangChain handler emit_step leaves recording the block to the engine."""
    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()

    context = {
        "event": "on_llm_start",
        "name": "gpt-4",
        "task_id": "task-001",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data={"prompt": "test"}, step_run_id="run-1")  # type: ignore[attr-defined]

    # The engine records the blocked step; the decorator integration must not record it again.
    kv.runner.record.assert_not_called()


def test_base_emit_step_blocked_step_has_correct_step_type() -> None:
    """The step the engine judged (and records) carries the kind and name."""
    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()

    context = {
        "event": "on_tool_start",
        "name": "send_email",
        "task_id": "task-001",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data=None, step_run_id="run-2")  # type: ignore[attr-defined]

    kv.runner.record.assert_not_called()
    intended = kv.runner.evaluate.call_args.args[0]
    assert intended.kind.value == "step.resource"
    assert intended.step_name == "send_email"


# ---------------------------------------------------------------------------
# Fix 2: langgraph.py _emit_step
# ---------------------------------------------------------------------------


def test_langgraph_emit_step_does_not_record_the_blocked_step() -> None:
    """LangGraph emit_step leaves recording the block to the engine."""
    handler = _make_langgraph_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()

    context = {
        "event": "on_llm_start",
        "name": "gpt-4",
        "task_id": "task-001",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data={"prompt": "test"}, step_run_id="run-lg-1")  # type: ignore[attr-defined]

    # The engine records the blocked step; the decorator integration must not record it again.
    kv.runner.record.assert_not_called()


# ---------------------------------------------------------------------------
# Fix 3: core.py add_step
# ---------------------------------------------------------------------------


def test_add_step_does_not_record_the_blocked_step() -> None:
    """Kyvvu.add_step() leaves recording the block to the engine."""
    kv = _make_kyvvu_with_mock_runner()

    kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)  # type: ignore[union-attr]
    kv.start_task()  # type: ignore[union-attr]

    kv.runner.evaluate.side_effect = _make_blocked_error()  # type: ignore[union-attr]

    with pytest.raises(KyvvuBlockedError):
        kv.add_step(  # type: ignore[union-attr]
            kind="step.model",
            step_name="gpt-4",
            input={"prompt": "test"},
        )

    # The engine records the blocked step; the decorator integration must not record it again.
    recorded_kinds = [c.args[0].kind.value for c in kv.runner.record.call_args_list]  # type: ignore[union-attr]
    assert recorded_kinds == ["task.start"]


def test_add_step_blocked_step_preserves_input() -> None:
    """The step the engine judged (and records) keeps input and properties."""
    kv = _make_kyvvu_with_mock_runner()

    kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)  # type: ignore[union-attr]
    kv.start_task()  # type: ignore[union-attr]

    kv.runner.evaluate.side_effect = _make_blocked_error()  # type: ignore[union-attr]

    with pytest.raises(KyvvuBlockedError):
        kv.add_step(  # type: ignore[union-attr]
            kind="step.model",
            step_name="gpt-4",
            input={"prompt": "test"},
            properties={"model": "gpt-4"},
        )

    recorded_kinds = [c.args[0].kind.value for c in kv.runner.record.call_args_list]  # type: ignore[union-attr]
    assert recorded_kinds == ["task.start"]
    intended = kv.runner.evaluate.call_args.args[0]  # type: ignore[union-attr]
    assert intended.input == {"prompt": "test"}
    assert intended.properties == {"model": "gpt-4", "call_id": intended.properties["call_id"]}
    assert intended.properties["call_id"]


# ---------------------------------------------------------------------------
# Cross-cutting: record failure must not suppress blocked error
# ---------------------------------------------------------------------------


def test_record_failure_does_not_suppress_blocked_error() -> None:
    """If runner.record() raises, KyvvuBlockedError is still propagated."""
    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()
    kv.runner.record.side_effect = RuntimeError("record failed")

    context = {
        "event": "on_llm_start",
        "name": "gpt-4",
        "task_id": "task-001",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data=None, step_run_id="run-fail")  # type: ignore[attr-defined]


# ---------------------------------------------------------------------------
# Issue 1: blocked step must flush task.error + end_task
# ---------------------------------------------------------------------------


def test_base_blocked_step_leaves_task_open() -> None:
    """When emit_step blocks, the task is NOT ended."""
    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()

    context = {
        "event": "on_llm_start",
        "name": "gpt-4",
        "task_id": "task-flush-001",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data=None, step_run_id="run-flush")  # type: ignore[attr-defined]

    kv.runner.record.assert_not_called()
    kv.runner.end_task.assert_not_called()


def test_base_emit_step_without_an_open_task_is_refused() -> None:
    """A step naming no open task is refused before evaluation or recording."""
    from kyvvu.exceptions import KyvvuConfigError

    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    for task_id in ("", "task-never-started"):
        context = {"event": "on_llm_start", "name": "gpt-4", "task_id": task_id}
        with pytest.raises(KyvvuConfigError, match="not open in this client"):
            handler.emit_step(context, input_data=None, step_run_id="run-no-task")  # type: ignore[attr-defined]

    kv.runner.evaluate.assert_not_called()
    kv.runner.record.assert_not_called()
    kv.runner.end_task.assert_not_called()


def test_langgraph_blocked_step_leaves_task_open() -> None:
    """LangGraph emit_step leaves the task open after a block."""
    handler = _make_langgraph_handler()
    kv = handler.kv  # type: ignore[attr-defined]

    kv.runner.evaluate.side_effect = _make_blocked_error()

    context = {
        "event": "on_tool_start",
        "name": "search_web",
        "task_id": "task-lg-flush",
    }

    with pytest.raises(KyvvuBlockedError):
        handler.emit_step(context, input_data=None, step_run_id="run-lg-flush")  # type: ignore[attr-defined]

    kv.runner.record.assert_not_called()
    kv.runner.end_task.assert_not_called()


def test_langchain_block_then_chain_error_closes_the_task_once() -> None:
    """blocked-step recording: the block leaves the task open; the framework's chain error closes it."""
    from uuid import uuid4

    handler = _make_langchain_handler()
    kv = handler.kv  # type: ignore[attr-defined]
    root = uuid4()

    handler.on_chain_start(serialized={"name": "Agent"}, inputs={}, run_id=root, parent_run_id=None)  # type: ignore[attr-defined]
    assert str(root) in kv._active_tasks

    kv.runner.evaluate.side_effect = _make_blocked_error()
    with pytest.raises(KyvvuBlockedError):
        handler.on_tool_start(  # type: ignore[attr-defined]
            serialized={"name": "send_email"}, input_str="x",
            run_id=uuid4(), parent_run_id=root,
        )
    kv.runner.end_task.assert_not_called()
    assert str(root) in kv._active_tasks

    kv.runner.evaluate.side_effect = None
    kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    handler.on_chain_error(error=_make_blocked_error(), run_id=root, parent_run_id=None)  # type: ignore[attr-defined]

    kv.runner.end_task.assert_called_once_with(str(root))
    errors = [
        c for c in kv.runner.record.call_args_list
        if c.args and c.args[0].kind.value == "task.error"
    ]
    assert len(errors) == 1
    assert str(root) not in kv._active_tasks
