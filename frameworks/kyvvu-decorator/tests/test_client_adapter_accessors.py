"""Client accessors expose the state framework adapters need without internals."""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from kyvvu import ActionKind, EvalContext, Kyvvu
from tests.registration_adapter import registration_reply


def _client(**kwargs: Any) -> Kyvvu:
    kv = Kyvvu(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="adapter",
        agent_id="agent-1",
        log_location="none",
        **kwargs,
    )
    kv._runner = MagicMock()
    return kv


def test_active_task_ids_follow_each_tasks_lifecycle() -> None:
    kv = _client()
    assert set(kv.active_task_ids) == set()

    first = kv.start_task("first")
    second = kv.start_task("second")
    assert set(kv.active_task_ids) == {first, second}

    kv.end_task(task_id=first)
    assert set(kv.active_task_ids) == {second}
    kv.end_task(task_id=second)
    assert set(kv.active_task_ids) == set()


def test_flush_task_error_records_one_error_and_closes_only_that_task() -> None:
    kv = _client()
    failed = kv.start_task("failed")
    surviving = kv.start_task("surviving")
    kv.runner.reset_mock()

    kv.flush_task_error(failed, RuntimeError("boom"))
    kv.flush_task_error(failed, RuntimeError("boom"))

    recorded = [call.args[0] for call in kv.runner.record.call_args_list]
    assert len(recorded) == 1
    assert recorded[0].kind == ActionKind.task_error
    assert recorded[0].task_id == failed
    assert recorded[0].properties["task"] == {
        "error": "boom",
        "error_type": "RuntimeError",
    }
    kv.runner.evaluate.assert_not_called()
    kv.runner.end_task.assert_called_once_with(failed)
    assert set(kv.active_task_ids) == {surviving}


def test_make_eval_context_uses_client_identity_settings_and_tool_declarations() -> None:
    kv = _client(
        environment="staging",
        risk_classification="limited",
        declared_tools=["lookup_order", "send_message"],
    )

    task_context = kv.make_eval_context("agent-1", "task-1")
    registration_context = kv.make_eval_context("agent-1")

    assert isinstance(task_context, EvalContext)
    assert task_context.agent_id == "agent-1"
    assert task_context.task_id == "task-1"
    assert task_context.environment == "staging"
    assert task_context.risk_classification == "limited"
    assert task_context.agent_allowed_tools == ["lookup_order", "send_message"]
    assert registration_context.task_id is None
    assert registration_context.agent_allowed_tools == task_context.agent_allowed_tools


def test_declared_and_classified_tools_are_visible_to_framework_adapters() -> None:
    kv = _client(
        declared_tools=["lookup_order", "send_message"],
        read_only_tools=["lookup_order"],
        write_tools=["send_message"],
    )

    assert set(kv.declared_tools) == {"lookup_order", "send_message"}
    assert set(kv.read_only_tools) == {"lookup_order"}
    assert set(kv.write_tools) == {"send_message"}


def test_declared_tools_reflect_registration_updates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kv = Kyvvu(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="adapter",
        declared_tools=["lookup_order"],
        log_location="none",
    )
    kv._runner = MagicMock()
    with registration_reply({"agent_id": "agent-1"}):
        kv.register_agent(name="Adapter", declared_tools=["send_message"])

    assert set(kv.declared_tools) == {"send_message"}
    assert kv.make_eval_context("agent-1", "task-1").agent_allowed_tools == ["send_message"]
