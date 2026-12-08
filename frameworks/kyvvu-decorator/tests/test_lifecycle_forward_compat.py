"""decorator integration lifecycle rules 1.0 fixes before the client-side audit chain.

- A task_id this client ended is never started again.
- Open intents are settled as abandoned before the closing boundary, so the
  boundary is the task's last recorded step.
- A boundary written with ``add_step`` has the same shape as one written by
  ``start_task``/``end_task``: ``aag_version`` on the start, never an output.
- An exception message with a lone surrogate does not break ``error_task``.
- Registration metadata must be I-JSON.
- ``kyvvu try`` records the trial task's ``task.start`` first.
"""

from __future__ import annotations

from typing import Any, List

import pytest
from kyvvu_engine import AAG_TASK_START_VERSION

from kyvvu import Kyvvu, KyvvuConfigError
from kyvvu import try_cmd
from kyvvu.exceptions import KyvvuValidationError
from kyvvu.schemas import ActionKind, Behavior, Verb


def _client() -> Kyvvu:
    return Kyvvu(agent_id="agent-1", policies=[], log_location="none")


def _spy(kv: Kyvvu) -> List[Behavior]:
    """Capture every step the engine records, in order."""
    recorded: List[Behavior] = []
    engine = kv.runner._engine
    original = engine.record

    def record(step: Behavior) -> Behavior:
        result = original(step)
        recorded.append(result)
        return result

    engine.record = record  # type: ignore[method-assign]
    return recorded


def test_start_task_refuses_an_id_this_client_ended() -> None:
    kv = _client()
    kv.start_task("t")
    kv.end_task("t")
    with pytest.raises(KyvvuConfigError, match="never reused"):
        kv.start_task("t")
    with pytest.raises(KyvvuConfigError, match="never reused"):
        kv.add_step("task.start", task_id="t")


@pytest.mark.parametrize("close", ["end_task", "error_task"])
def test_abandoned_intents_are_recorded_before_the_closing_boundary(close: str) -> None:
    kv = _client()
    recorded = _spy(kv)
    tid = kv.start_task()
    intent = Behavior(
        agent_id="agent-1", task_id=tid, kind=ActionKind.step_resource,
        verb=Verb.GET, step_name="read",
    )
    kv.runner.evaluate(intent, kv.make_eval_context("agent-1", tid))
    getattr(kv, close)(tid)

    kinds = [step.kind for step in recorded]
    assert kinds[-1] in (ActionKind.task_end, ActionKind.task_error)
    assert kinds[-2] is ActionKind.step_resource
    assert recorded[-2].output == {"status": "abandoned"}
    assert recorded[-2].seq is not None and recorded[-1].seq is not None
    assert recorded[-2].seq < recorded[-1].seq


def test_add_step_boundaries_have_the_start_task_shape() -> None:
    kv = _client()
    recorded = _spy(kv)
    kv.add_step("task.start", task_id="adhoc")
    kv.add_step("task.end", task_id="adhoc")
    kv.start_task("lifecycle")
    kv.end_task("lifecycle")

    adhoc, lifecycle = recorded[:2], recorded[2:]
    for start in (adhoc[0], lifecycle[0]):
        assert start.aag_version == AAG_TASK_START_VERSION
        assert "agent" in start.properties
    assert all(step.output is None and step.input is None for step in recorded)


@pytest.mark.parametrize("field", ["output", "input", "action_id"])
def test_add_step_refuses_a_boundary_with_step_fields(field: str) -> None:
    kv = _client()
    kv.start_task("t")
    value: Any = "x" if field == "action_id" else {"status": "success"}
    with pytest.raises(KyvvuValidationError, match="task boundary"):
        kv.add_step("task.end", task_id="t", **{field: value})


def test_error_task_survives_a_lone_surrogate_in_the_message() -> None:
    kv = _client()
    recorded = _spy(kv)
    tid = kv.start_task()
    kv.error_task(tid, error=ValueError("bad \udc80 byte"))
    error = recorded[-1]
    assert error.kind is ActionKind.task_error
    assert "\udc80" not in error.properties["task"]["error"]
    assert "�" in error.properties["task"]["error"]


@pytest.mark.parametrize(
    "metadata",
    [{"score": float("nan")}, {"big": 2**60}, {"tuple": (1, 2)}, {"s": "\udc80"}],
)
def test_register_agent_refuses_metadata_that_is_not_ijson(metadata: dict[str, Any]) -> None:
    kv = Kyvvu(api_url="http://127.0.0.1:9", api_key="KvKey-x", agent_key="agent")
    with pytest.raises(KyvvuValidationError, match="I-JSON"):
        kv.register_agent(name="a", purpose="p", metadata=metadata)


def test_kyvvu_try_records_task_start_first() -> None:
    from kyvvu_engine import EvalContext, KyvvuRunner

    runner = KyvvuRunner(policies=[], log_location="none", incident_location="none", sweep_enabled=False)
    scenario = try_cmd._Scenario(
        agent_id="trial-agent", task_id="trial-task", risk_classification="minimal",
        allowed_tools=[], steps=[{"step_name": "s", "kind": "step.model"}], origin="test",
    )
    context = EvalContext(agent_id="trial-agent", task_id="trial-task", environment="development")
    try_cmd._open_trial_task(runner, scenario, context)
    try_cmd._evaluate(runner, try_cmd._make_behavior(scenario, scenario.steps[0]), context)

    history = runner._engine.get_history("trial-task")
    assert [step.kind for step in history] == [ActionKind.task_start, ActionKind.step_model]
