"""Identifier grammar in the engine (chain v2 forward compatibility, the rule-contract freeze).

- Public engine checks use the engine's single grammar and error messages.
- A ``task_id`` the caller passes is refused with ``KyvvuValidationError``
  before anything is recorded; it is never mapped.
- Names and ids a framework supplies are normalised or mapped, never refused.
- ``kyvvu try`` records a blocked step once (the engine does), as a real run does.
"""

from __future__ import annotations

import hashlib
from types import SimpleNamespace
from typing import Any, List

import pytest
import kyvvu_engine
from kyvvu_engine import (
    Action,
    EvalContext,
    EvalResult,
    KyvvuBlockedError,
    KyvvuRunner,
    check_action_id,
    check_step_name,
    check_task_id,
)
from kyvvu_engine import _identifiers as engine_grammar

from kyvvu import Kyvvu
from kyvvu import try_cmd
from kyvvu.exceptions import KyvvuValidationError
from kyvvu.schemas import ActionKind, Behavior

BAD_TASK_IDS = ["run/42", "", "a" * 101, "has space", "tab\t", "trailing\n", "ünï"]


def _client() -> Kyvvu:
    return Kyvvu(agent_id="agent-1", policies=[], log_location="none")


def _spy(kv: Kyvvu) -> List[Behavior]:
    recorded: List[Behavior] = []
    engine = kv.runner._engine
    original = engine.record

    def record(step: Behavior) -> Behavior:
        result = original(step)
        recorded.append(result)
        return result

    engine.record = record  # type: ignore[method-assign]
    return recorded


# -- public checks use the engine's single grammar ---------------------------


@pytest.mark.parametrize(
    "name",
    ["check_task_id", "check_action_id", "check_step_name"],
)
def test_public_checks_use_the_engine_grammar(name: str) -> None:
    assert name in kyvvu_engine.__all__
    assert getattr(kyvvu_engine, name) is getattr(engine_grammar, name)


@pytest.mark.parametrize("value", ["ok", "run/42", "", "a" * 300, "x\n", 5])
@pytest.mark.parametrize("check", ["check_task_id", "check_action_id", "check_step_name"])
def test_public_checks_agree_with_the_engine(check: str, value: Any) -> None:
    def outcome(fn: Any) -> str:
        try:
            return "ok:" + fn(value)
        except ValueError as exc:
            return "error:" + str(exc)

    assert outcome(getattr(kyvvu_engine, check)) == outcome(getattr(engine_grammar, check))


# -- explicit task ids are refused -----------------------------------------


@pytest.mark.parametrize("bad", BAD_TASK_IDS)
def test_start_task_refuses_a_bad_task_id_before_recording(bad: str) -> None:
    kv = _client()
    recorded = _spy(kv)
    rule = r"task_id .*: use letters, digits and \. _ : - only \(1-100 characters\)"
    with pytest.raises(KyvvuValidationError, match=rule):
        kv.start_task(bad)
    assert recorded == []
    assert kv.active_task_ids == frozenset()
    assert kv.current_task_id is None


def test_the_error_names_the_id_and_the_rule() -> None:
    with pytest.raises(KyvvuValidationError) as info:
        _client().start_task("run/42")
    assert str(info.value) == "task_id 'run/42': use letters, digits and . _ : - only (1-100 characters)"


@pytest.mark.parametrize("call", ["resume_task", "end_task", "idle_task", "error_task", "add_step"])
def test_every_task_id_argument_is_checked(call: str) -> None:
    kv = _client()
    recorded = _spy(kv)
    kv.start_task("good-1")
    before = len(recorded)
    with pytest.raises(KyvvuValidationError, match="task_id 'run/42'"):
        if call == "add_step":
            kv.add_step("step.model", task_id="run/42")
        elif call == "error_task":
            kv.error_task(task_id="run/42", error=RuntimeError("x"))
        else:
            getattr(kv, call)("run/42")
    assert len(recorded) == before


def test_add_step_refuses_a_bad_action_id_or_step_name() -> None:
    kv = _client()
    tid = kv.start_task()
    with pytest.raises(KyvvuValidationError, match="action_id 'a b'"):
        kv.add_step("step.model", task_id=tid, action_id="a b")
    with pytest.raises(KyvvuValidationError, match="step_name"):
        kv.add_step("step.model", task_id=tid, step_name="x\x00y")
    with pytest.raises(KyvvuValidationError, match="step_name"):
        kv.add_step("step.model", task_id=tid, step_name="n" * 256)


def test_valid_ids_at_the_limits_are_accepted() -> None:
    kv = _client()
    tid = kv.start_task("A.b_c:d-" + "9" * 92)
    assert len(tid) == 100
    kv.add_step("step.model", task_id=tid, action_id="a" * 255, step_name="ü" * 255)
    kv.end_task(tid)


def test_generated_task_ids_comply() -> None:
    kv = _client()
    engine_grammar.check_task_id(kv.start_task())


# -- framework-supplied values are normalised, never refused ----------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("search", "search"),
        ("a\x00b\nc\x85", "a�b�c�"),
        ("x" * 300, "x" * 254 + "…"),
        ("", "unnamed"),
        ("bad\ud800", "bad�"),
    ],
)
def test_capture_step_name(raw: str, expected: str) -> None:
    assert Kyvvu.capture_step_name(raw) == expected
    assert check_step_name(Kyvvu.capture_step_name(raw)) == expected


def test_compliant_ids_keep_a_valid_id_and_map_the_rest_deterministically() -> None:
    assert Kyvvu.compliant_task_id("run-42") == "run-42"
    mapped = Kyvvu.compliant_task_id("thread/42")
    assert mapped == "x-" + hashlib.sha256(b"thread/42").hexdigest()[:32]
    assert mapped == Kyvvu.compliant_task_id("thread/42")
    check_task_id(mapped)
    check_task_id(Kyvvu.compliant_task_id("t" * 500))
    check_action_id(Kyvvu.compliant_action_id("toolu 1"))
    assert Kyvvu.compliant_action_id("a" * 255) == "a" * 255


def test_decorator_normalises_a_long_or_control_character_function_name() -> None:
    kv = _client()
    recorded = _spy(kv)

    def tool() -> int:
        return 1

    tool.__name__ = "tool\n" + "n" * 400
    decorated = kv.step(kind="step.model")(tool)
    tid = kv.start_task()
    assert decorated() == 1
    kv.end_task(tid)
    names = [b.step_name for b in recorded if b.kind is ActionKind.step_model]
    assert names and all(len(n) <= 255 and "\n" not in n for n in names)
    assert names[0].startswith("tool�nnn")


def test_task_boundary_name_from_context_is_normalised() -> None:
    kv = _client()
    recorded = _spy(kv)
    tid = kv.start_task(context={"name": "crew\x07" + "c" * 400})
    kv.end_task(tid)
    start = recorded[0]
    assert start.kind is ActionKind.task_start
    assert len(start.step_name) <= 255 and "\x07" not in start.step_name


def test_framework_adapter_maps_a_noncompliant_task_id() -> None:
    from kyvvu.integrations._base import FrameworkAdapter

    kv = _client()
    recorded = _spy(kv)
    adapter = FrameworkAdapter(kv)
    tid = adapter.emit_task_start({"event": "on_chain_start", "name": "graph"}, task_id="thread/7")
    assert tid == Kyvvu.compliant_task_id("thread/7")
    assert recorded[0].properties["raw"] == {"task_id": "thread/7"}
    adapter.emit_task_end({"event": "on_chain_end", "name": "graph"}, task_id=tid)


# -- kyvvu try records a block --------------------------------------------


def _trial(count_attempts: bool) -> List[str]:
    policies = [{
        "name": "needs a prior exec attempt",
        "rule_type": "history_contains",
        "params": {"kind": "step.exec", "count_attempts": count_attempts},
        "enforcement_point": "step_execution",
        "severity": "critical",
    }]
    runner = KyvvuRunner(
        policies=policies, policy_file="", api_url="", api_key=None, agent_key=None,
        policy_cache_path="", log_location="none", incident_location="none",
        sweep_enabled=False,
    )
    runner.ensure_policies()
    scenario = try_cmd._Scenario(
        agent_id="local-agent", task_id="kyvvu-try", risk_classification="minimal",
        allowed_tools=["a", "b"],
        steps=[{"kind": "step.exec", "step_name": "a"}, {"kind": "step.exec", "step_name": "b"}],
        origin="test",
    )
    context = EvalContext(agent_id="local-agent", task_id="kyvvu-try")
    try_cmd._open_trial_task(runner, scenario, context)
    return [
        try_cmd._evaluate(runner, try_cmd._make_behavior(scenario, step), context).action
        for step in scenario.steps
    ]


def test_try_records_a_blocked_step_so_counted_attempts_match_a_real_run() -> None:
    # The first exec is blocked (no exec before it). Recorded as a blocked
    # attempt, it satisfies the same rule for the second when attempts count...
    assert _trial(count_attempts=True) == ["block", "allow"]
    # ...and does not when they do not.
    assert _trial(count_attempts=False) == ["block", "block"]


def test_try_leaves_recording_the_block_to_the_engine() -> None:
    recorded: List[Behavior] = []
    runner = SimpleNamespace(
        evaluate=lambda b, c: (_ for _ in ()).throw(KyvvuBlockedError(
            EvalResult(action=Action.block, risk_score=1.0, action_id="act-9"), step_name=b.step_name,
        )),
        record=recorded.append,
    )
    behavior = Behavior(agent_id="a", task_id="t", kind=ActionKind.step_gate, step_name="g")
    decision = try_cmd._evaluate(runner, behavior, None)
    assert decision.action == "block"
    # The engine's evaluate() records the blocked step (D1); a second record
    # of its action_id would be refused.
    assert recorded == []
