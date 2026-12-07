"""Tests for the @kv.step decorator (updated for Phase 3).

All HTTP calls are eliminated via a mock runner -- no running API required.

Covers:
- Successful evaluate + record flow
- KyvvuBlockedError propagates without calling record()
- Function exceptions are recorded with status=failed then re-raised
- Input capture (default on / explicit off)
- Output capture (default on / explicit off)
- Custom step_name and properties forwarded to Behavior
- Missing agent_id raises KyvvuConfigError
- String step_type coercion

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError, KyvvuConfigError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import (
    Action,
    ActionKind,
    Behavior,
    EvalResult,
    Verb,
)

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def clear_task_context():
    """Reset the task context var before every test."""
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


@pytest.fixture
def kv():
    """Return a Kyvvu instance wired to a mock runner with an active task."""
    instance = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent-001", agent_id="agent-001")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    instance._runner = mock_runner
    # Start a task (this calls evaluate+record for task.start)
    instance.start_task("task-001")
    # Reset mock so test assertions only see step-level calls
    mock_runner.reset_mock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    return instance


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------


def test_evaluate_and_record_called_on_success(kv):
    """evaluate() is called before execution; record() is called after."""
    @kv.step(ActionKind.step_model)
    def chat(prompt):
        return {"answer": "42"}

    result = chat("what is the answer?")

    assert result == {"answer": "42"}
    kv.runner.evaluate.assert_called_once()
    kv.runner.record.assert_called_once()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.task_id == "task-001"
    assert intended.kind == ActionKind.step_model
    assert intended.verb is None
    assert intended.output is None

    completed: Behavior = kv.runner.record.call_args[0][0]
    assert completed.output is not None
    assert completed.output["status"] == "success"


def test_context_passed_to_evaluate(kv):
    """EvalContext forwarded to evaluate() carries agent_id and task_id."""
    @kv.step(ActionKind.step_model)
    def noop():
        return None

    noop()

    from kyvvu.schemas import EvalContext
    context: EvalContext = kv.runner.evaluate.call_args[0][1]
    assert context.agent_id == "agent-001"
    assert context.task_id == "task-001"


def test_step_name_defaults_to_function_name(kv):
    @kv.step(ActionKind.step_model)
    def my_llm_call():
        return "ok"

    my_llm_call()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.step_name == "my_llm_call"


def test_custom_step_name_forwarded(kv):
    @kv.step(ActionKind.step_model, step_name="chat-gpt4o")
    def call_llm():
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.step_name == "chat-gpt4o"


def test_properties_forwarded(kv):
    props = {"target": {"domain": "api.example.com"}, "model": "gpt-4o"}

    @kv.step(ActionKind.step_model, properties=props)
    def call_llm():
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    # Properties are deep-merged with template defaults, caller keys present
    assert intended.properties.get("target", {}).get("domain") == "api.example.com"


def test_meta_forwarded(kv):
    m = {"parent_task_id": "parent-001", "parent_agent_id": "orchestrator"}

    @kv.step(ActionKind.step_model, meta=m)
    def call_llm():
        return "ok"

    call_llm()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.meta == m


# ---------------------------------------------------------------------------
# Input capture
# ---------------------------------------------------------------------------


def test_input_captured_by_default(kv):
    @kv.step(ActionKind.step_model)
    def greet(name: str, formal: bool = False):
        return f"Hello, {name}"

    greet("Alice", formal=True)

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.input is not None
    assert intended.input["name"] == "Alice"
    assert intended.input["formal"] is True


def test_input_not_captured_when_disabled(kv):
    @kv.step(ActionKind.step_model, capture_input=False)
    def secret(password: str):
        return "done"

    secret("hunter2")

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.input is None


# ---------------------------------------------------------------------------
# Output capture
# ---------------------------------------------------------------------------


def test_output_captured_by_default(kv):
    @kv.step(ActionKind.step_model)
    def compute():
        return 42

    compute()

    completed: Behavior = kv.runner.record.call_args[0][0]
    assert completed.output is not None
    assert completed.output["status"] == "success"
    assert "result" in completed.output
    assert completed.output["execution_time_seconds"] >= 0.0


def test_output_capture_distinguishes_omitted_result_from_none_return(kv):
    @kv.step(ActionKind.step_model, capture_output=False)
    def compute():
        return 42

    compute()

    completed: Behavior = kv.runner.record.call_args[0][0]
    assert completed.output["status"] == "success"
    assert completed.output["execution_time_seconds"] >= 0.0
    assert "result" not in completed.output

    @kv.step(ActionKind.step_model)
    def complete_without_value():
        return None

    assert complete_without_value() is None

    completed: Behavior = kv.runner.record.call_args[0][0]
    assert completed.output["status"] == "success"
    assert "result" in completed.output
    assert completed.output["result"] is None


# ---------------------------------------------------------------------------
# Block / error paths
# ---------------------------------------------------------------------------


def test_blocked_step_raises_before_execution(kv):
    from kyvvu_engine.schemas import PolicyResult

    kv.runner.evaluate.side_effect = KyvvuBlockedError(
        EvalResult(
            action=Action.block, risk_score=1.0,
            policies=[PolicyResult(
                policy_id=1, name="block-all", severity="critical",
                violated=True, violation_details={"reason": "blocked"},
            )],
        ),
        step_name="chat",
    )
    executed = []

    @kv.step(ActionKind.step_model)
    def chat(prompt):
        executed.append(True)
        return "should not reach"

    with pytest.raises(KyvvuBlockedError):
        chat("hello")

    # The wrapped function never runs.
    assert executed == []
    # blocked-step recording: a block never ends the task, so the caller can approve and retry,
    # or call error_task / end_task itself. The engine records the blocked
    # step inside evaluate() (D1); the decorator records nothing of its own.
    kv.runner.record.assert_not_called()
    kv.runner.end_task.assert_not_called()
    assert kv.current_task_id is not None


def test_function_exception_records_failed_step(kv):
    @kv.step(ActionKind.step_resource, Verb.GET)
    def fetch(url: str):
        raise ConnectionError("network is down")

    with pytest.raises(ConnectionError, match="network is down"):
        fetch("http://example.com")

    kv.runner.record.assert_called_once()
    completed: Behavior = kv.runner.record.call_args[0][0]
    assert completed.output["status"] == "failed"
    assert "network is down" in completed.output["error"]


# ---------------------------------------------------------------------------
# Misc
# ---------------------------------------------------------------------------


def test_step_string_step_type_accepted(kv):
    @kv.step("step.model")
    def chat():
        return "ok"

    chat()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.kind == ActionKind.step_model
    assert intended.verb is None


def test_missing_agent_id_raises_config_error():
    kv_no_id = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="agent-001")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv_no_id._runner = mock_runner

    @kv_no_id.step(ActionKind.step_model)
    def chat():
        return "ok"

    with pytest.raises(KyvvuConfigError, match="no agent_id"):
        chat()


def test_task_boundary_step_type_emits_in_the_step_namespace():
    """The decorator emits the requested task-boundary step type."""
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner

    @kv.step(ActionKind.task_start)
    def start_workflow():
        return None

    start_workflow()

    intended: Behavior = kv.runner.evaluate.call_args[0][0]
    assert intended.kind is ActionKind.task_start
    assert intended.kind.value == "task.start"
    assert not hasattr(intended, "granularity")


def test_empty_call_captures_an_empty_input(kv):
    @kv.step(ActionKind.step_resource, Verb.GET)
    def operation():
        return 'done'

    operation()
    assert kv.runner.evaluate.call_args[0][0].input == {}


def test_policy_input_preserves_long_strings_and_collections(kv):
    from kyvvu_engine import MAX_STRING_LENGTH, MAX_COLLECTION_ITEMS

    @kv.step(ActionKind.step_resource, Verb.GET)
    def operation(value):
        return 'done'

    value = {'text': 'x' * (MAX_STRING_LENGTH + 1), 'items': list(range(MAX_COLLECTION_ITEMS + 1))}
    operation(value)
    assert kv.runner.evaluate.call_args[0][0].input == {'value': value}


def test_a_pending_gate_needs_an_explicit_boolean_answer(kv):
    pending = kv.start_gate('Approve?')
    kv.runner.reset_mock()
    with pytest.raises(ValueError, match='boolean'):
        kv.finish_gate(pending, 'yes')
    kv.runner.record.assert_not_called()
