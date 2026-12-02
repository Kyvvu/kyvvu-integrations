"""A policy block never ends the task, on any surface (#575, settles #566).

``@kv.step`` (sync and async) and ``kv.add_step`` raise and leave the task
open. The engine records the blocked step inside ``evaluate()`` (D1); the mock
runner here does not, so these tests check that the SDK never records it too. The caller then chooses: ``error_task``,
``end_task``, or an approval gate and a retry inside the same task.
"""
from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import Action, ActionKind, EvalResult, PolicyResult, Verb


@pytest.fixture(autouse=True)
def _clear_context() -> Any:
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _blocked() -> EvalResult:
    return EvalResult(
        action=Action.block,
        risk_score=1.0,
        policies=[PolicyResult(policy_id=1, name="p", severity="critical", violated=True)],
    )


def _kv() -> Kyvvu:
    """A client whose runner blocks any step named ``danger*``."""
    kv = Kyvvu(api_url="http://t", api_key="KvKey-t", agent_key="a", agent_id="ag-1")
    runner = MagicMock()

    def evaluate(behavior: Any, context: Any) -> EvalResult:
        if behavior.step_name.startswith("danger"):
            raise KyvvuBlockedError(_blocked(), step_name=behavior.step_name)
        return EvalResult(action=Action.allow, risk_score=0.0)

    runner.evaluate.side_effect = evaluate
    kv._runner = runner
    return kv


def _recorded(kv: Kyvvu) -> list[Any]:
    return [c.args[0] for c in kv.runner.record.call_args_list]


def _blocked_steps(kv: Kyvvu) -> list[Any]:
    return [
        b for b in _recorded(kv) if b.output and b.output.get("status") == "blocked"
    ]


class TestDecoratorBlock:
    def test_sync_block_leaves_the_task_open_and_records_nothing_itself(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        def danger() -> int:
            return 1

        tid = kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            danger()

        assert kv.current_task_id == tid
        assert tid in kv._active_tasks
        kv.runner.end_task.assert_not_called()
        assert _blocked_steps(kv) == []
        assert [b.kind for b in _recorded(kv)] == [ActionKind.task_start]

    def test_async_block_leaves_the_task_open_and_records_nothing_itself(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        async def danger_async() -> int:
            return 1

        async def run() -> tuple[str, str | None]:
            tid = kv.start_task()
            with pytest.raises(KyvvuBlockedError):
                await danger_async()
            return tid, kv.current_task_id

        tid, current = asyncio.run(run())
        assert current == tid
        assert tid in kv._active_tasks
        kv.runner.end_task.assert_not_called()
        assert _blocked_steps(kv) == []

    def test_the_wrapped_function_does_not_run(self) -> None:
        kv = _kv()
        ran: list[bool] = []

        @kv.step(ActionKind.step_exec)
        def danger() -> None:
            ran.append(True)

        kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            danger()
        assert ran == []

    def test_the_caller_can_end_the_task_in_error_afterwards(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        def danger() -> None: ...

        tid = kv.start_task()
        with pytest.raises(KyvvuBlockedError) as info:
            danger()
        kv.error_task(error=info.value)

        kinds = [b.kind for b in _recorded(kv)]
        assert kinds.count(ActionKind.task_error) == 1
        kv.runner.end_task.assert_called_once_with(tid)
        assert tid not in kv._active_tasks

    def test_a_hard_block_refuses_successful_closure_afterwards(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        def danger() -> None: ...

        tid = kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            danger()
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()
        assert _recorded(kv)[-1].kind is ActionKind.task_error
        kv.runner.end_task.assert_called_once_with(tid)

    def test_a_step_after_a_block_runs_in_the_same_task(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        def danger() -> None: ...

        @kv.step(ActionKind.step_model)
        def chat() -> str:
            return "ok"

        tid = kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            danger()
        assert chat() == "ok"
        assert {b.task_id for b in _recorded(kv)} == {tid}


class TestAddStepAndDecoratorAgree:
    def test_same_state_after_a_block_on_both_routes(self) -> None:
        kv = _kv()

        @kv.step(ActionKind.step_exec)
        def danger() -> None: ...

        tid = kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            danger()
        via_decorator = (kv.current_task_id, tid in kv._active_tasks)

        with pytest.raises(KyvvuBlockedError):
            kv.add_step(ActionKind.step_exec, "danger")
        via_add_step = (kv.current_task_id, tid in kv._active_tasks)

        assert via_decorator == via_add_step == (tid, True)
        assert _blocked_steps(kv) == []
        kv.runner.end_task.assert_not_called()


class TestClosedTasks:
    def test_error_task_with_the_id_of_a_closed_task_raises(self) -> None:
        kv = _kv()
        tid = kv.start_task()
        kv.end_task()
        before = len(_recorded(kv))

        with pytest.raises(KyvvuConfigError, match="not open in this client"):
            kv.error_task(tid)
        assert len(_recorded(kv)) == before
        assert kv.runner.end_task.call_count == 1

    def test_error_task_twice_raises_the_second_time(self) -> None:
        kv = _kv()
        tid = kv.start_task()
        kv.error_task(tid, error=RuntimeError("x"))
        with pytest.raises(KyvvuConfigError):
            kv.error_task(tid, error=RuntimeError("x"))
        assert [b.kind for b in _recorded(kv)].count(ActionKind.task_error) == 1

    def test_flush_task_error_is_idempotent(self) -> None:
        kv = _kv()
        tid = kv.start_task()
        exc = RuntimeError("x")
        kv.flush_task_error(tid, exc)
        kv.flush_task_error(tid, exc)
        assert [b.kind for b in _recorded(kv)].count(ActionKind.task_error) == 1
        assert kv.runner.end_task.call_count == 1
        assert tid not in kv._active_tasks

    def test_flush_task_error_ignores_an_unknown_task(self) -> None:
        kv = _kv()
        kv.flush_task_error("never-started", RuntimeError("x"))
        kv.runner.record.assert_not_called()
        kv.runner.end_task.assert_not_called()


class TestNoSilentAttachAfterClose:
    def test_closing_my_task_does_not_attach_me_to_another_lone_task(self) -> None:
        kv = _kv()
        other = kv.start_task("task-other")
        # Another request's task: a different context owns it.
        _current_task_id.set(None)
        mine = kv.start_task("task-mine")
        assert kv.current_task_id == mine

        kv.end_task()

        assert other in kv._active_tasks and mine not in kv._active_tasks
        assert kv.current_task_id is None

        @kv.step(ActionKind.step_model)
        def chat() -> str:
            return "x"

        with pytest.raises(KyvvuConfigError, match="no active task"):
            chat()
        assert other in kv._active_tasks

    def test_a_fresh_context_cannot_resume_a_lone_task_implicitly(self) -> None:
        """Another request must select the lone task before it can record a step."""
        kv = _kv()
        tid = kv.start_task("task-lone")
        _current_task_id.set(None)
        assert kv.current_task_id is None
        with pytest.raises(KyvvuConfigError, match="resume_task"):
            kv.add_step(ActionKind.step_model, "chat")
        assert tid in kv._active_tasks

    def test_start_task_sets_the_current_task_after_a_close(self) -> None:
        kv = _kv()
        kv.start_task("a")
        kv.end_task()
        tid = kv.start_task("b")
        assert kv.current_task_id == tid

    def test_closing_another_task_does_not_clear_my_context(self) -> None:
        kv = _kv()
        other = kv.start_task("task-other")
        mine = kv.start_task("task-mine")
        assert kv.current_task_id == mine
        kv.end_task(other)
        assert kv.current_task_id == mine


class TestApproveAndRetryInOneTask:
    """The flow this decision exists for, against the real engine."""

    def test_block_then_gate_then_retry_succeeds_in_one_task(self) -> None:
        from kyvvu_engine import KyvvuSettings

        policy = {
            "id": 1,
            "name": "gate before exec",
            "enforcement_point": "step_execution",
            "rule_type": "step_requires_gate",
            "params": {"target_kinds": ["step.exec"], "gate_kind": "human"},
            "severity": "critical",
            "enabled": True,
        }
        kv = Kyvvu(
            settings=KyvvuSettings(
                policies=[policy], agent_key="a", log_location=None,
                incident_location=None, sweep_enabled=False,
            ),
            agent_id="ag-1",
        )
        try:
            @kv.step(ActionKind.step_exec)
            def run_it() -> str:
                return "ran"

            tid = kv.start_task()
            with pytest.raises(KyvvuBlockedError):
                run_it()

            assert kv.current_task_id == tid
            kv.add_step(
                ActionKind.step_gate, "human_approval",
                properties={"kind": "human"}, output={"decision": "pass"},
            )
            assert run_it() == "ran"
            kv.end_task()
        finally:
            kv.runner.stop()

    def test_a_taint_recorded_before_a_block_still_applies_after_it(self) -> None:
        from kyvvu_engine import KyvvuSettings

        policies = [
            {
                "id": 1, "name": "taint", "enforcement_point": "step_execution",
                "rule_type": "tainted_path_block",
                "params": {"taint_kind": "step.credential", "target_kinds": ["step.exec"]},
                "severity": "critical", "enabled": True,
            },
            {
                "id": 2, "name": "no messages", "enforcement_point": "step_execution",
                "rule_type": "step_forbidden_for_classification",
                "params": {"forbidden_kind": "step.message", "agent_risk_classifications": ["high"]},
                "severity": "critical", "enabled": True,
            },
        ]
        kv = Kyvvu(
            settings=KyvvuSettings(
                policies=policies, agent_key="a", log_location=None,
                incident_location=None, sweep_enabled=False,
            ),
            agent_id="ag-1",
            risk_classification="high",
        )
        try:
            tid = kv.start_task()
            kv.add_step(ActionKind.step_credential, "read_secret", verb=Verb.GET)
            with pytest.raises(KyvvuBlockedError):
                kv.add_step(ActionKind.step_message, "say", verb=Verb.POST)
            assert kv.current_task_id == tid
            with pytest.raises(KyvvuBlockedError):
                kv.add_step(ActionKind.step_exec, "run")
            with pytest.raises(KyvvuBlockedError):
                kv.end_task()
        finally:
            kv.runner.stop()
