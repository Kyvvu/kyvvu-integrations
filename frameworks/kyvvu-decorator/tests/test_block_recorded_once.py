"""A blocked step appears exactly once in the exported trace, on every surface.

The engine records a blocked ``step.*`` itself inside ``evaluate()``, with its
evaluation under ``meta["kyvvu.eval"]``, before it raises
``KyvvuBlockedError`` (D1). The decorator integration, the adapters and ``kyvvu try`` must not
record it again: a second record of the action_id is refused. The caller still
gets ``KyvvuBlockedError`` exactly as before, and the task stays open.
"""
from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Iterator

import pytest
from kyvvu_engine import KyvvuSettings

from kyvvu import FrameworkAdapter, Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _current_task_id
from kyvvu.schemas import ActionKind, Verb

_POLICIES = [{
    "id": 1, "name": "no exec", "enforcement_point": "step_execution",
    "rule_type": "step_forbidden_for_classification",
    "params": {"forbidden_kind": "step.exec", "agent_risk_classifications": ["high"]},
    "severity": "critical", "enabled": True,
}]


@pytest.fixture(autouse=True)
def _clear_context() -> Iterator[None]:
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


@pytest.fixture()
def kv(tmp_path: Path) -> Iterator[Kyvvu]:
    client = Kyvvu(
        settings=KyvvuSettings(
            policies=_POLICIES, agent_key="a", log_location=str(tmp_path / "trace.jsonl"),
            incident_location=None, sweep_enabled=False,
        ),
        agent_id="ag-1",
        risk_classification="high",
    )
    yield client
    client.runner.stop()


def _trace(kv: Kyvvu, tmp_path: Path) -> list[dict[str, Any]]:
    assert kv.flush(timeout=5)
    path = tmp_path / "trace.jsonl"
    rows: list[dict[str, Any]] = []
    for line in path.read_text().splitlines():
        record = json.loads(line)
        rows.extend(record["steps"] if "steps" in record else [record])
    # Incidents share the sink: keep the steps only.
    return [r for r in rows if "kind" in r and "enforcement_point" not in r]


def _assert_blocked_once(rows: list[dict[str, Any]], step_name: str) -> dict[str, Any]:
    blocked = [r for r in rows if (r.get("output") or {}).get("status") == "blocked"]
    assert [r["step_name"] for r in blocked] == [step_name]
    step = blocked[0]
    assert step["action_id"]
    assert step["meta"]["kyvvu.eval"]["action"] == "block"
    assert len({r.get("action_id") for r in rows if r.get("action_id")}) == len(
        [r for r in rows if r.get("action_id")]
    )
    return step


def test_decorator_sync(kv: Kyvvu, tmp_path: Path) -> None:
    @kv.step(ActionKind.step_exec)
    def run_it() -> str:
        return "ran"

    tid = kv.start_task()
    with pytest.raises(KyvvuBlockedError) as exc:
        run_it()
    assert tid in kv.active_task_ids
    with pytest.raises(KyvvuBlockedError):
        kv.end_task()
    step = _assert_blocked_once(_trace(kv, tmp_path), "run_it")
    assert step["action_id"] == exc.value.result.action_id
    assert step["seq"] == exc.value.result.recorded_seq


def test_decorator_async(kv: Kyvvu, tmp_path: Path) -> None:
    @kv.step(ActionKind.step_exec)
    async def run_it() -> str:
        return "ran"

    async def main() -> None:
        kv.start_task()
        with pytest.raises(KyvvuBlockedError):
            await run_it()
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()

    asyncio.run(main())
    _assert_blocked_once(_trace(kv, tmp_path), "run_it")


def test_add_step(kv: Kyvvu, tmp_path: Path) -> None:
    kv.start_task()
    with pytest.raises(KyvvuBlockedError):
        kv.add_step(ActionKind.step_exec, "shell", input={"cmd": "ls"})
    with pytest.raises(KyvvuBlockedError):
        kv.end_task()
    step = _assert_blocked_once(_trace(kv, tmp_path), "shell")
    assert step["input"] == {"cmd": "ls"}


def test_framework_adapter(kv: Kyvvu, tmp_path: Path) -> None:
    class _Adapter(FrameworkAdapter):
        template_name = "decorator"

    adapter = _Adapter(kv)
    tid = kv.start_task()
    with pytest.raises(KyvvuBlockedError):
        adapter.emit_step(
            {"kind": "step.exec", "name": "shell", "task_id": tid}, {"cmd": "ls"}, "run-1",
        )
    assert tid in kv.active_task_ids
    kv.end_task()
    _assert_blocked_once(_trace(kv, tmp_path), "shell")


def test_a_retry_after_a_block_records_a_second_distinct_step(kv: Kyvvu, tmp_path: Path) -> None:
    kv.start_task()
    for _ in range(2):
        with pytest.raises(KyvvuBlockedError):
            kv.add_step(ActionKind.step_exec, "shell", verb=None)
    kv.add_step(ActionKind.step_resource, "read", verb=Verb.GET)
    with pytest.raises(KyvvuBlockedError):
        kv.end_task()
    rows = _trace(kv, tmp_path)
    blocked = [r for r in rows if (r.get("output") or {}).get("status") == "blocked"]
    assert len(blocked) == 2
    assert blocked[0]["action_id"] != blocked[1]["action_id"]
