"""Verify on_custom_event captures events and maps to step.unknown."""
from __future__ import annotations

from .conftest import run_id

from kyvvu_engine.schemas import Action, EvalResult


def test_custom_event_captured(handler) -> None:  # type: ignore[no-untyped-def]
    """on_custom_event emits a step with the event name."""
    root = run_id()
    event_run = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_custom_event(
        name="user_feedback",
        data={"score": 5},
        run_id=event_run,
        parent_run_id=root,
    )

    handler.kv.runner.evaluate.assert_called_once()
    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.kind.value == "step.unknown"
    assert behavior.step_name == "user_feedback"


def test_custom_event_default_name(handler) -> None:  # type: ignore[no-untyped-def]
    """Empty event name falls back to 'custom_event' via template default."""
    root = run_id()
    event_run = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_custom_event(
        name="",
        data=None,
        run_id=event_run,
        parent_run_id=root,
    )

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    # Empty string matches template default
    assert behavior.kind.value == "step.unknown"


def test_custom_event_records_data(handler) -> None:  # type: ignore[no-untyped-def]
    """Custom event input_data contains the event data payload."""
    root = run_id()
    event_run = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    handler.on_custom_event(
        name="checkpoint",
        data={"progress": 0.5},
        run_id=event_run,
        parent_run_id=root,
    )

    # Step is evaluated and recorded
    handler.kv.runner.evaluate.assert_called_once()
    handler.kv.runner.record.assert_called_once()

    behavior = handler.kv.runner.evaluate.call_args[0][0]
    assert behavior.input == {"data": {"progress": 0.5}}


def test_multiple_custom_events(handler) -> None:  # type: ignore[no-untyped-def]
    """Multiple custom events produce multiple steps."""
    root = run_id()

    handler.on_chain_start(
        serialized={"name": "Graph"},
        inputs={},
        run_id=root,
        parent_run_id=None,
    )
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

    for name in ["event_a", "event_b", "event_c"]:
        handler.on_custom_event(
            name=name,
            data={},
            run_id=run_id(),
            parent_run_id=root,
        )

    assert handler.kv.runner.evaluate.call_count == 3
    names = [
        call[0][0].step_name
        for call in handler.kv.runner.evaluate.call_args_list
    ]
    assert names == ["event_a", "event_b", "event_c"]


def test_repeated_and_long_custom_event_names_get_distinct_bounded_action_ids(handler) -> None:  # type: ignore[no-untyped-def]
    """The action_id never carries the event name: two events with one name in
    one runnable must not share an id, and a long name must not push the id
    past the API's 255 characters (a 422 would lose the batch)."""
    root = run_id()
    event_run = run_id()
    handler.on_chain_start(serialized={"name": "Graph"}, inputs={}, run_id=root, parent_run_id=None)
    handler.kv.runner.reset_mock()
    handler.kv.runner.evaluate.side_effect = lambda b, _ctx: EvalResult(
        action=Action.allow, risk_score=0.0, action_id=b.action_id,
    )

    long_name = "n" * 1000
    for name in ("progress", "progress", long_name):
        handler.on_custom_event(name=name, data=None, run_id=event_run, parent_run_id=root)

    evaluated = [call.args[0] for call in handler.kv.runner.evaluate.call_args_list]
    ids = [b.action_id for b in evaluated]
    assert len(set(ids)) == 3
    assert all(len(i) <= 255 for i in ids)
    # The step_name is normalised to the 255-character limit, never refused.
    assert [b.step_name for b in evaluated] == ["progress", "progress", long_name[:254] + "\u2026"]
    recorded = [call.args[0].action_id for call in handler.kv.runner.record.call_args_list]
    assert recorded == ids
