"""Two threads reaching ``Kyvvu.runner`` first together share one runner.

The runner is built lazily. Unguarded, two threads that both saw ``None``
each built one, the second replacing the first -- and a task started on the
replaced runner was unknown to the one that stayed, so the next step in it
was refused with ``TaskStateError: task ... is not open``. It showed up as an
intermittent failure of a concurrent-visitors test in kyvvu-demos.
"""

from __future__ import annotations

import threading
import time
from typing import Any

import pytest

import kyvvu.core
from kyvvu import ActionKind, Kyvvu
from kyvvu_engine.io.settings import KyvvuSettings


def _client() -> Kyvvu:
    settings = KyvvuSettings(
        api_url="http://test",
        api_key="",
        agent_key="lazy-runner",
        policies=[],
        explicit_fields=frozenset({"policies"}),
        log_location="none",
        incident_location="none",
        sweep_enabled=False,
    )
    kv = Kyvvu(settings=settings)
    kv.agent_id = "agent-lazy-runner"
    return kv


def test_concurrent_first_access_builds_one_runner(monkeypatch: pytest.MonkeyPatch) -> None:
    real_runner = kyvvu.core.KyvvuRunner
    built: list[Any] = []

    def slow_runner(*args: Any, **kwargs: Any) -> Any:
        # Widen the window between "is it None?" and "set it" so both threads
        # are inside it at once, every run.
        time.sleep(0.05)
        runner = real_runner(*args, **kwargs)
        built.append(runner)
        return runner

    monkeypatch.setattr(kyvvu.core, "KyvvuRunner", slow_runner)
    kv = _client()
    start = threading.Barrier(2)
    seen: list[Any] = []

    def first_touch() -> None:
        start.wait(timeout=5)
        seen.append(kv.runner)

    threads = [threading.Thread(target=first_touch) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    try:
        assert len(built) == 1
        assert seen == [built[0], built[0]]
    finally:
        for runner in built:
            runner.stop()


def test_tasks_started_concurrently_stay_open(monkeypatch: pytest.MonkeyPatch) -> None:
    real_runner = kyvvu.core.KyvvuRunner

    def slow_runner(*args: Any, **kwargs: Any) -> Any:
        time.sleep(0.05)
        return real_runner(*args, **kwargs)

    monkeypatch.setattr(kyvvu.core, "KyvvuRunner", slow_runner)
    kv = _client()
    start = threading.Barrier(2)
    errors: list[BaseException] = []

    def visitor(name: str) -> None:
        try:
            start.wait(timeout=5)
            task_id = kv.start_task()
            kv.add_step(ActionKind.step_model, f"{name}-model", task_id=task_id)
            kv.end_task(task_id)
        except BaseException as exc:  # noqa: BLE001 - reported below
            errors.append(exc)

    threads = [threading.Thread(target=visitor, args=(name,)) for name in ("alice", "bob")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    try:
        assert errors == []
    finally:
        kv.runner.stop()
