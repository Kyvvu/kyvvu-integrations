"""A request must name its task before it can record or close work."""

from __future__ import annotations

import asyncio
from contextvars import Context
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu import _task_context
from kyvvu.schemas import Action, ActionKind, EvalResult, Verb
from kyvvu_engine import KyvvuSettings


def _client() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent", agent_id="agent-1")
    runner = MagicMock()
    runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = runner
    return kv


def test_decorated_step_in_a_fresh_request_requires_resuming_the_task() -> None:
    kv = _client()
    kv.start_task("first-request")
    ran: list[bool] = []

    @kv.step(ActionKind.step_model)
    def generate_reply() -> None:
        ran.append(True)

    def second_request() -> None:
        with pytest.raises(KyvvuConfigError) as raised:
            generate_reply()
        message = str(raised.value)
        assert "kv.resume_task(task_id)" in message
        assert "task_id=" not in message
        assert "kv.start_task" not in message

    Context().run(second_request)
    assert ran == []
    assert "first-request" in kv._active_tasks


def test_async_decorated_step_in_a_fresh_request_requires_resuming_the_task() -> None:
    kv = _client()
    kv.start_task("first-request")
    ran: list[bool] = []

    @kv.step(ActionKind.step_model)
    async def generate_reply() -> None:
        ran.append(True)

    def second_request() -> None:
        with pytest.raises(KyvvuConfigError) as raised:
            asyncio.run(generate_reply())
        message = str(raised.value)
        assert "kv.resume_task(task_id)" in message
        assert "task_id=" not in message
        assert "kv.start_task" not in message

    Context().run(second_request)
    assert ran == []
    assert "first-request" in kv._active_tasks


def test_add_step_in_a_fresh_request_names_both_explicit_task_options() -> None:
    kv = _client()
    kv.start_task("first-request")

    def second_request() -> None:
        with pytest.raises(KyvvuConfigError) as raised:
            kv.add_step(ActionKind.step_resource, "send_reply", verb=Verb.POST)
        assert "resume_task" in str(raised.value)
        assert "task_id=" in str(raised.value)

    Context().run(second_request)
    assert [call.args[0].step_name for call in kv.runner.record.call_args_list] == ["task.start"]


@pytest.mark.parametrize("method", ["end_task", "idle_task", "error_task"])
def test_task_lifecycle_in_a_fresh_request_names_both_explicit_task_options(method: str) -> None:
    kv = _client()
    kv.start_task("first-request")

    def second_request() -> None:
        with pytest.raises(KyvvuConfigError) as raised:
            getattr(kv, method)()
        assert "resume_task" in str(raised.value)
        assert "task_id=" in str(raised.value)

    Context().run(second_request)
    assert "first-request" in kv._active_tasks


def test_resuming_a_task_in_a_fresh_request_records_steps_on_that_task() -> None:
    kv = _client()
    kv.start_task("first-request")

    def second_request() -> None:
        kv.resume_task("first-request")
        kv.add_step(ActionKind.step_resource, "send_reply", verb=Verb.POST)

    Context().run(second_request)
    recorded = [call.args[0] for call in kv.runner.record.call_args_list]
    assert [(step.step_name, step.task_id) for step in recorded] == [
        ("task.start", "first-request"),
        ("send_reply", "first-request"),
    ]


def test_passing_task_id_in_a_fresh_request_records_the_named_task() -> None:
    kv = _client()
    kv.start_task("first-request")

    Context().run(
        kv.add_step, ActionKind.step_resource, "send_reply",
        verb=Verb.POST, task_id="first-request",
    )

    recorded = [call.args[0] for call in kv.runner.record.call_args_list]
    assert recorded[-1].task_id == "first-request"


def test_an_approval_in_one_request_cannot_authorize_another_requests_send() -> None:
    policy = {
        "name": "Require human approval before sending a reply",
        "enforcement_point": "step_execution",
        "rule_type": "step_requires_gate",
        "params": {"target_kinds": ["step.resource"], "target_verb": "POST", "gate_kind": "human"},
        "severity": "critical",
        "enabled": True,
    }
    kv = Kyvvu(
        agent_id="shared-agent",
        settings=KyvvuSettings(
            policies=[policy], agent_key="shared-agent", log_location="none",
            incident_location="none", sweep_enabled=False,
        ),
    )
    try:
        kv.start_task("request-a")
        kv.add_step(
            ActionKind.step_gate, "approve_reply",
            properties={"kind": "human"}, output={"decision": "pass"},
        )

        def request_b_with_its_own_task() -> None:
            kv.start_task("request-b")
            with pytest.raises(KyvvuBlockedError) as blocked:
                kv.add_step(ActionKind.step_resource, "send_reply", verb=Verb.POST)
            assert kv.current_task_id == "request-b"
            kv.error_task(error=blocked.value)

        Context().run(request_b_with_its_own_task)
        assert "request-b" not in kv._active_tasks

        def request_b_without_a_selected_task() -> None:
            with pytest.raises(KyvvuConfigError, match="resume_task"):
                kv.add_step(ActionKind.step_resource, "send_reply", verb=Verb.POST)

        Context().run(request_b_without_a_selected_task)
        assert "request-a" in kv._active_tasks
        kv.add_step(ActionKind.step_resource, "send_reply", verb=Verb.POST)
        kv.end_task()
    finally:
        kv.runner.stop()


def test_closed_task_context_guard_is_absent() -> None:
    assert not hasattr(_task_context, "_task_closed_here")
