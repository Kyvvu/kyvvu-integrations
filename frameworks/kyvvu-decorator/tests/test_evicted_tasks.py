"""A task the engine evicted is gone from the client too, whoever looks first."""
from __future__ import annotations

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, suppress
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu import Behavior, FrameworkAdapter, Kyvvu, KyvvuBlockedError, KyvvuConfigError, TaskClosedError, core
from kyvvu._task_context import _current_task_id
from kyvvu_engine import KyvvuSettings
from kyvvu_integration_tests.recovery import Sink

NO_DELETE = {
    "name": "no delete", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {
        "rule_type": "field_matches_regex", "params": {"field": "step_name", "pattern": "^delete$"},
    }},
}
NOTHING = [0] * 6


@pytest.fixture
def client() -> Any:
    clients: list[Kyvvu] = []

    def build(**settings: Any) -> tuple[Kyvvu, Sink]:
        settings = {"sweep_enabled": False, "log_location": "none", "policies": [NO_DELETE], **settings}
        kv, sink = Kyvvu(agent_id="a", settings=KyvvuSettings(**settings)), Sink()
        kv.runner._exporters.append(sink)
        clients.append(kv)
        return kv, sink

    _current_task_id.set(None)
    yield build
    for kv in clients:
        kv.runner.stop()
    _current_task_id.set(None)


def evict(kv: Kyvvu) -> None:
    kv.runner.sweep_stale_tasks(-1)


def evict_and_look(kv: Kyvvu) -> None:
    evict(kv)
    assert kv.active_task_ids == frozenset()


def states(kv: Kyvvu) -> tuple[Any, ...]:
    return (
        kv._active_tasks, kv._started_tasks, kv._hard_blocks, kv._call_ids, kv._pending_gate_intents,
        kv._approval_owners,
    )


def held(kv: Kyvvu) -> list[int]:
    return [len(state) for state in states(kv)]


def read(kv: Kyvvu, task_id: str | None = None, **fields: Any) -> None:
    kv.add_step("step.resource", **{"step_name": "read", "verb": "GET", "task_id": task_id, **fields})


def crash(kv: Kyvvu) -> str:
    """Leave a task open with a used call id, a retained block, an unanswered question and a tool call."""
    task_id = kv.start_task()
    read(kv, properties={"call_id": "used"})
    with pytest.raises(KyvvuBlockedError):
        read(kv, step_name="delete")
    kv.start_gate("ok?")
    kv.claim_approval(a_step(task_id), "request")
    return task_id


def a_step(task_id: str | None) -> Behavior:
    return Behavior(
        agent_id="a", task_id=task_id, kind="step.resource", verb="GET", step_name="read", properties={"call_id": "c"},
    )


def start_step(kv: Kyvvu, task_id: str) -> None:
    kv.add_step("task.start", task_id=task_id)


@pytest.mark.parametrize("use", [
    Kyvvu.require_open_task, Kyvvu.push_task_context, Kyvvu.resume_task, Kyvvu.end_task, Kyvvu.error_task,
    Kyvvu.idle_task, read, Kyvvu.start_task, start_step,
])
def test_every_entry_point_refuses_an_evicted_task_and_drops_its_state(client, use) -> None:
    kv, sink = client()
    task_id = crash(kv)
    evict(kv)
    recorded = len(sink.steps)
    with pytest.raises(KyvvuConfigError, match="is not (open|active)|already ended"):
        use(kv, task_id)
    assert held(kv) == NOTHING
    assert len(sink.steps) == recorded


def test_flushing_an_evicted_task_does_nothing(client, caplog) -> None:
    kv, _ = client()
    task_id = crash(kv)
    evict(kv)
    kv.flush_task_error(task_id, RuntimeError("late"))
    assert "Failed to flush" not in caplog.text
    assert held(kv) == NOTHING


def test_the_background_sweeper_is_enough(client) -> None:
    kv, _ = client(sweep_enabled=True, sweep_interval_seconds=0.01, task_max_age_seconds=1)
    task_id = kv.start_task()
    deadline = time.monotonic() + 10
    while kv.active_task_ids and time.monotonic() < deadline:
        time.sleep(0.01)
    assert not kv.task_ended(task_id)
    assert held(kv) == NOTHING


def test_a_task_that_is_still_starting_is_kept(client) -> None:
    kv, _ = client()
    waiting, go = threading.Event(), threading.Event()
    record = kv.runner.record

    def slow(behavior: Any) -> Any:
        if behavior.task_id == "slow":
            waiting.set()
            assert go.wait(10)
        return record(behavior)

    with patch.object(kv.runner, "record", slow), ThreadPoolExecutor(1) as pool:
        starting = pool.submit(kv.start_task, "slow")
        try:
            assert waiting.wait(10)
            assert not kv.runner.is_task_open("slow")
            for _ in range(core._CHECKS_PER_START + 1):
                kv.start_task()
            assert "slow" in kv.active_task_ids
        finally:
            go.set()
        starting.result(10)
    kv.end_task("slow")


def test_a_task_ended_by_another_thread_while_it_starts_counts_as_ended(client) -> None:
    kv, _ = client()
    record = kv.runner.record

    def ended_meanwhile(behavior: Any) -> Any:
        recorded = record(behavior)
        if behavior.kind.value == "task.start":
            kv.end_task(behavior.task_id)
        return recorded

    with patch.object(kv.runner, "record", ended_meanwhile):
        kv.start_task("short")
    assert held(kv) == NOTHING
    assert kv.task_ended("short")


@pytest.mark.parametrize("end", [Kyvvu.end_task, lambda kv, task_id: kv.flush_task_error(task_id, OSError())])
def test_a_task_counts_as_open_until_its_end_is_delivered(client, end) -> None:
    kv, sink = client()
    seen = []

    def deliver(agent_id: str, task_id: str, steps: list[Any]) -> bool:
        seen.append(task_id in kv.active_task_ids)
        return True

    task_id = kv.start_task()
    with patch.object(sink, "export_task", deliver):
        end(kv, task_id)
    assert seen == [True]
    assert kv.task_ended(task_id)


def test_an_end_that_fails_in_the_engine_leaves_nothing(client) -> None:
    kv, _ = client()
    task_id = crash(kv)
    with patch.object(kv.runner, "end_task", side_effect=OSError), pytest.raises(OSError):
        kv.error_task(task_id)
    assert held(kv) == NOTHING


def test_the_id_of_a_blocked_start_is_refused(client) -> None:
    kv, _ = client()
    with pytest.raises(KyvvuBlockedError):
        kv.add_step("task.start", "delete", task_id="blocked")
    with pytest.raises(KyvvuConfigError, match="already ended"):
        kv.start_task("blocked")


def test_later_starts_drop_crashed_tasks_without_anyone_asking(client, monkeypatch) -> None:
    monkeypatch.setattr(core, "_CLOSED_TASK_LIMIT", 20)
    kv, _ = client()
    alive = {kv.start_task() for _ in range(core._CHECKS_PER_START)}
    for _ in range(40):
        crash(kv)
    with patch.object(time, "monotonic", return_value=time.monotonic() + 60):
        for task_id in alive:
            read(kv, task_id)
        kv.runner.sweep_stale_tasks(30)
    for _ in range(40):
        last = kv.start_task()
        kv.end_task(last)
    assert kv.task_ended(last)
    assert kv._active_tasks == alive
    assert held(kv) == [len(alive), len(alive), 0, len(alive), 0, 0]
    assert len(kv._closed_tasks) == 20


def test_the_checks_per_call_do_not_grow_with_the_open_tasks(client) -> None:
    kv, _ = client()
    adapter = FrameworkAdapter(kv)
    decorated = kv.step("step.resource", verb="GET")(lambda: None)

    def adapter_run() -> None:
        _current_task_id.set("ended")
        task_id = adapter.emit_task_start({"kind": "task.start", "name": "one"})
        adapter.emit_step({"kind": "step.model", "name": "m", "task_id": task_id}, None, task_id)
        adapter.record_step(task_id)

    def checks() -> int:
        with patch.object(kv.runner, "is_task_open", wraps=kv.runner.is_task_open) as asked:
            adapter_run()
            decorated()
        return asked.call_count

    for _ in range(core._CHECKS_PER_START):
        kv.start_task()
    few = checks()
    for _ in range(50):
        kv.start_task()
    assert checks() == few


@pytest.mark.parametrize("late, step, error", [
    ("make_eval_context", read, KyvvuConfigError),
    ("preview_step", lambda kv: kv.start_gate("ok?"), KyvvuConfigError),
    ("_retain_block", lambda kv: read(kv, step_name="delete"), KyvvuBlockedError),
    ("_retain_block", lambda kv: read(kv, properties={"call_id": "used"}), TaskClosedError),
    ("_retain_block", lambda kv: read(kv, input={"text": "x" * 300_000}), TaskClosedError),
    ("refuse_call_id", lambda kv: kv.refuse_call_id(a_step(kv.current_task_id)), None),
], ids=["call-id", "question", "block", "reused-id", "oversized", "refused-id"])
def test_a_late_writer_does_not_bring_an_evicted_task_back(client, late, step, error) -> None:
    kv, _ = client()
    crash(kv)
    original = getattr(kv, late)

    def after_eviction(*args: Any) -> Any:
        evict_and_look(kv)
        return original(*args)

    with patch.object(kv, late, after_eviction), pytest.raises(error) if error else nullcontext():
        step(kv)
    assert held(kv) == NOTHING


def let_run(other: threading.Thread) -> None:
    """Start *other* once and give it time to finish, unless a lock makes it wait."""
    if other.ident is None:
        other.start()
        other.join(0.2)


@pytest.mark.parametrize("check, meanwhile, write", [
    ("require_open_task", evict_and_look, lambda kv, step: kv.evaluate_step(step, kv.make_eval_context("a"))),
    ("require_open_task", evict_and_look, lambda kv, step: kv.evaluate_pending_gate(step, kv.make_eval_context("a"))),
    ("require_open_task", evict_and_look, lambda kv, step: kv.claim_approval(step, "request")),
    ("_is_open", lambda kv: kv._release_task("t"), lambda kv, step: kv._retain_block(step.task_id, "block")),
    ("_is_open", evict_and_look, lambda kv, step: kv.refuse_call_id(step)),
    ("_is_open", evict_and_look, lambda kv, step: kv._task_started(step.task_id)),
    ("_is_open", lambda kv: kv._end_in_engine("t") or kv._release_task("t"), lambda kv, step: kv._task_started("t")),
], ids=["call-id", "question", "approval", "block-while-closing", "refused-id", "rotation", "rotation-while-closing"])
def test_a_check_and_the_write_after_it_are_one_step(client, check, meanwhile, write) -> None:
    kv, _ = client()
    for task_id in ("one", "two", "t"):
        kv.start_task(task_id)
    other = threading.Thread(target=meanwhile, args=(kv,))
    step = a_step("t")
    original = getattr(kv, check)

    def checked(task_id: str) -> Any:
        result = original(task_id)
        let_run(other)
        return result

    with patch.object(kv, check, checked), suppress(TaskClosedError):
        write(kv, step)
    other.join(10)
    assert not any("t" in state for state in states(kv))


def test_a_look_during_an_end_does_not_call_it_an_eviction(client) -> None:
    kv, _ = client()
    kv.start_task("t")
    other = threading.Thread(target=kv.end_task, args=("t",))
    original = kv.runner.is_task_open
    with patch.object(kv.runner, "is_task_open", lambda task_id: let_run(other) or original(task_id)):
        kv.require_open_task("t")
        other.join(10)
    assert kv.task_ended("t")


def test_a_retained_block_never_becomes_a_success(client) -> None:
    kv, sink = client()
    task_id = crash(kv)
    require = kv.require_open_task

    def late(checked: str) -> None:
        require(checked)
        evict_and_look(kv)

    with patch.object(kv, "require_open_task", late), pytest.raises(TaskClosedError):
        kv.end_task(task_id)
    assert "task.end" not in [step["kind"] for step in sink.steps]


def test_a_function_that_outlives_its_task_is_not_recorded(client, caplog) -> None:
    kv, sink = client()
    kv.start_task()
    assert kv.step("step.resource", verb="GET")(lambda: evict(kv) or "result")() == "result"
    assert "no longer open" in caplog.text
    assert [step["kind"] for step in sink.steps] == ["task.start", "step.resource", "task.idle"]


def test_an_adapter_follows_the_eviction_of_its_own_tasks_only(client) -> None:
    kv, _ = client()
    adapter = FrameworkAdapter(kv)
    evicted = adapter.emit_task_start({"kind": "task.start", "name": "one"})
    evict(kv)
    fresh = adapter.emit_task_start({"kind": "task.start", "name": "two"})
    assert not kv.task_ended(evicted)
    assert not adapter.task_is_open(evicted)
    assert adapter.task_is_open(fresh)
    assert not adapter.task_is_open(kv.start_task())
    with pytest.raises(KyvvuConfigError, match="manages its own task"):
        adapter.emit_task_start({"kind": "task.start", "name": "three"})


@pytest.mark.parametrize("evicted", [True, False])
def test_an_eviction_inside_a_closing_callback_is_logged_but_other_errors_are_raised(client, caplog, evicted) -> None:
    kv, _ = client()
    adapter = FrameworkAdapter(kv)
    task_id = adapter.emit_task_start({"kind": "task.start", "name": "one"})

    def close() -> None:
        if evicted:
            evict(kv)
            kv.error_task(task_id)
        raise KyvvuConfigError("bad template")

    with nullcontext() if evicted else pytest.raises(KyvvuConfigError, match="bad template"):
        adapter.safe_end_task(task_id, close)
    assert ("flush failed" in caplog.text) is evicted
