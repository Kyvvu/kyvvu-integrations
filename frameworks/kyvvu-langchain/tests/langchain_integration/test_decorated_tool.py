"""``@kv.step`` on a function the handler runs as a tool is an error."""
from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu._task_context import _active_tools, _current_task_id
from kyvvu.exceptions import KyvvuBlockedError, KyvvuConfigError
from kyvvu_langchain import KyvvuLangChainHandler
from kyvvu_engine.schemas import Action, EvalResult


@pytest.fixture(autouse=True)
def _clear() -> None:
    _current_task_id.set(None)
    _active_tools.set(())


def _setup() -> tuple[Kyvvu, KyvvuLangChainHandler]:
    kv = Kyvvu(api_key="k", agent_id="ag-1")
    kv._runner = MagicMock()
    return kv, KyvvuLangChainHandler(kv)


def _tool(handler: KyvvuLangChainHandler, name: str, run, root):  # type: ignore[no-untyped-def]
    handler.on_tool_start({"name": name}, "in", run_id=run, parent_run_id=root, name=name)


def test_decorated_tool_raises_with_guidance_and_clears_the_context() -> None:
    kv, handler = _setup()

    @kv.step(kind="step.resource", verb="GET")
    def get_invoice() -> str:
        return "inv"

    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "get_invoice", run, root)
    with pytest.raises(KyvvuConfigError) as exc:
        get_invoice()
    message = str(exc.value)
    assert "already running and recording" in message
    assert "Remove the @kv.step" in message
    assert "rename the helper" in message
    handler.on_tool_error(exc.value, run_id=run, parent_run_id=root)
    assert _active_tools.get() == ()
    # Outside a tool the same function is fine again.
    assert get_invoice() == "inv"


def test_decorated_helper_inside_a_tool_records_both_steps_in_one_task() -> None:
    kv, handler = _setup()

    @kv.step(kind="step.resource", verb="GET")
    def helper() -> str:
        return "ok"

    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "run_tool", run, root)
    helper()
    handler.on_tool_end("done", run_id=run, parent_run_id=root)
    rows = [
        (c.args[0].task_id, c.args[0].step_name)
        for c in kv._runner.record.call_args_list
        if c.args[0].step_name in ("helper", "run_tool")
    ]
    assert rows == [(str(root), "helper"), (str(root), "run_tool")]
    assert _active_tools.get() == ()


def test_add_step_inside_a_tool_works() -> None:
    kv, handler = _setup()
    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "send_email", run, root)
    kv.add_step("step.resource", step_name="gate_note", verb="GET")
    handler.on_tool_end("sent", run_id=run, parent_run_id=root)
    names = [c.args[0].step_name for c in kv._runner.record.call_args_list]
    assert "gate_note" in names and "send_email" in names


def test_nested_tools_unwind_and_the_innermost_name_is_the_one_checked() -> None:
    kv, handler = _setup()

    @kv.step(kind="step.resource", verb="GET")
    def outer() -> str:
        return "x"

    root, a, b = uuid4(), uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "outer", a, root)
    _tool(handler, "inner", b, a)
    assert outer() == "x"  # the innermost running tool is "inner"
    handler.on_tool_end("i", run_id=b, parent_run_id=a)
    with pytest.raises(KyvvuConfigError):
        outer()  # now "outer" is the current tool
    handler.on_tool_end("o", run_id=a, parent_run_id=root)
    assert _active_tools.get() == ()


def test_ending_the_task_clears_any_leftover_tool() -> None:
    kv, handler = _setup()
    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "never_finished", run, root)
    handler.on_chain_end({}, run_id=root)
    assert _active_tools.get() == ()


def test_blocked_helper_inside_a_tool_keeps_the_task_open() -> None:
    """After blocked-step recording: evaluate, block, tool error, task open.

    The engine records the blocked helper inside evaluate() (D1); the mock
    runner here does not, and neither the decorator nor the handler may.
    """
    kv, handler = _setup()

    @kv.step(kind="step.resource", verb="GET")
    def helper() -> str:
        return "never"

    root, run = uuid4(), uuid4()
    handler.on_chain_start({"name": "Agent"}, {}, run_id=root)
    _tool(handler, "run_tool", run, root)
    kv._runner.reset_mock()

    def evaluate(behavior, _ctx):  # type: ignore[no-untyped-def]
        if behavior.step_name == "helper":
            raise KyvvuBlockedError(EvalResult(action=Action.block, risk_score=1.0), "helper")

    kv._runner.evaluate.side_effect = evaluate
    with pytest.raises(KyvvuBlockedError) as exc:
        helper()
    handler.on_tool_error(exc.value, run_id=run, parent_run_id=root)

    sequence = []
    for c in kv._runner.method_calls:
        if c[0] in ("evaluate", "record"):
            sequence.append((c[0], c.args[0].step_name, (c.args[0].output or {}).get("status")))
        elif c[0] != "is_task_open":
            sequence.append((c[0],))
    assert sequence == [
        ("evaluate", "helper", None),
        ("record", "run_tool", "failed"),
    ]
    assert str(root) in kv._active_tasks
    kv._runner.end_task.assert_not_called()
    assert _active_tools.get() == ()
