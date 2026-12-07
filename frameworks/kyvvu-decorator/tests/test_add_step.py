"""Tests for the kv.add_step() ad-hoc step recording method."""
from __future__ import annotations

import threading
from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuValidationError
from kyvvu.schemas import Action, ActionKind, Behavior, EvalResult, PolicyResult, Verb


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


def _make_kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return kv


class TestAddStep:

    def test_step_without_explicit_output_records_a_completion(self):
        kv = _make_kv()
        kv.start_task("t1")

        kv.add_step(kind="step.model", step_name="call_model")

        completed: Behavior = kv.runner.record.call_args_list[-1].args[0]
        assert completed.kind is ActionKind.step_model
        assert completed.output is not None
        assert "result" not in completed.output

    def test_add_step_with_active_task(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.add_step(
            kind="step.gate",
            step_name="approval",
            input={"action": "send"},
            output={"decision": "pass", "result": "pass"},
        )
        assert kv.runner.evaluate.call_count == 2
        assert kv.runner.record.call_count == 2
        behavior: Behavior = kv.runner.evaluate.call_args_list[1][0][0]
        assert behavior.kind == ActionKind.step_gate
        assert behavior.step_name == "approval"
        assert behavior.task_id == "t1"
        assert behavior.agent_id == "ag-1"
        assert behavior.input == {"action": "send"}
        assert behavior.output == {"decision": "pass", "result": "pass"}

    def test_add_step_no_active_task_raises(self):
        kv = _make_kv()
        with pytest.raises(KyvvuConfigError, match="no active task"):
            kv.add_step(kind="step.gate")

    def test_add_step_explicit_task_id(self):
        kv = _make_kv()
        kv.start_task("explicit-t1")
        kv.start_task("other")
        kv.add_step(kind="step.gate", task_id="explicit-t1")
        behavior: Behavior = kv.runner.evaluate.call_args[0][0]
        assert behavior.task_id == "explicit-t1"

    def test_add_step_policy_block(self):
        kv = _make_kv()
        kv.start_task("t1")
        block_result = EvalResult(
            action=Action.block, risk_score=1.0,
            policies=[PolicyResult(
                policy_id=1, name="block-step", severity="critical",
                violated=True,
            )],
        )
        kv.runner.evaluate.side_effect = [
            KyvvuBlockedError(block_result, step_name="step.gate"),
        ]
        with pytest.raises(KyvvuBlockedError):
            kv.add_step(kind="step.gate")
        # Only task.start: the engine records the blocked step itself (D1).
        assert kv.runner.record.call_count == 1

    def test_add_step_with_decorator_same_task(self):
        kv = _make_kv()
        kv.start_task("t1")

        @kv.step(kind="step.model")
        def my_func():
            return "ok"

        my_func()
        kv.add_step(kind="step.gate", step_name="check")
        assert kv.runner.record.call_count == 3
        third_behavior: Behavior = kv.runner.evaluate.call_args_list[2][0][0]
        assert third_behavior.kind == ActionKind.step_gate

    def test_add_step_contextvar_isolation(self):
        errors: list[Exception] = []

        def run_task(kv: Kyvvu, task_id: str, step_name: str) -> None:
            try:
                kv.start_task(task_id)
                kv.add_step(kind="step.gate", step_name=step_name)
                kv.end_task()
            except Exception as e:
                errors.append(e)

        kv1 = _make_kv()
        kv2 = _make_kv()
        t1 = threading.Thread(target=run_task, args=(kv1, "thread-t1", "s1"))
        t2 = threading.Thread(target=run_task, args=(kv2, "thread-t2", "s2"))
        t1.start()
        t2.start()
        t1.join()
        t2.join()
        assert not errors

        for call in kv1.runner.evaluate.call_args_list:
            behavior: Behavior = call[0][0]
            assert behavior.task_id == "thread-t1"

        for call in kv2.runner.evaluate.call_args_list:
            behavior = call[0][0]
            assert behavior.task_id == "thread-t2"

    def test_add_step_string_coercion(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.add_step(kind="step.resource", verb="GET", step_name="fetch")
        behavior: Behavior = kv.runner.evaluate.call_args_list[1][0][0]
        assert behavior.kind == ActionKind.step_resource
        assert behavior.verb == Verb.GET

    def test_add_step_no_agent_id_raises(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a")
        kv._runner = MagicMock()
        with pytest.raises(KyvvuConfigError, match="no agent_id"):
            kv.add_step(kind="step.gate")

    def test_add_step_defaults(self):
        kv = _make_kv()
        kv.start_task("t1")
        kv.add_step(kind="step.gate")
        behavior: Behavior = kv.runner.evaluate.call_args_list[1][0][0]
        assert behavior.step_name == "step.gate"
        assert behavior.input is None
        assert behavior.output is None
        assert behavior.verb is None
        assert behavior.properties == {"kind": "human", "call_id": behavior.properties["call_id"]}
        assert behavior.properties["call_id"]

    def test_add_step_bad_step_type_raises_validation_error(self):
        """Unknown step_type string raises KyvvuValidationError listing valid values."""
        kv = _make_kv()
        kv.start_task("t1")
        with pytest.raises(KyvvuValidationError) as exc:
            kv.add_step(kind="step.bogus")
        msg = str(exc.value)
        assert "step.bogus" in msg
        # Lists at least one known valid value.
        assert ActionKind.step_model.value in msg

    def test_add_step_bad_verb_raises_validation_error(self):
        """Unknown verb string raises KyvvuValidationError listing valid values."""
        kv = _make_kv()
        kv.start_task("t1")
        with pytest.raises(KyvvuValidationError) as exc:
            kv.add_step(kind="step.resource", verb="FLY")
        msg = str(exc.value)
        assert "FLY" in msg
        assert Verb.GET.value in msg
