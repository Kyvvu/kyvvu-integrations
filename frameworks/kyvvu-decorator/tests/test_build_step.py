"""FrameworkAdapter.build_step() builds the step that emit_step() evaluates, and changes nothing."""
from kyvvu import Kyvvu
from kyvvu.integrations._base import FrameworkAdapter


class Sink:
    def __init__(self) -> None:
        self.steps: list[dict] = []

    def export_task(self, agent_id: str, task_id: str, steps: list[dict]) -> bool:
        self.steps.extend(steps)
        return True


def _adapter() -> tuple[FrameworkAdapter, Kyvvu, Sink]:
    kv, sink = Kyvvu(agent_id="build-step", api_key="", log_location="none", policies=[]), Sink()
    kv.runner._exporters.append(sink)
    return FrameworkAdapter(kv), kv, sink


def test_build_step_records_and_stores_nothing():
    adapter, kv, sink = _adapter()
    task_id = kv.start_task()
    context = {"event": "on_tool_start", "name": "lookup", "task_id": task_id, "call_id": "call-1"}

    built = adapter.build_step(context, {"query": "x"}, "run-1")

    assert (built.task_id, built.step_name, built.properties["call_id"]) == (task_id, "lookup", "call-1")
    assert built.input == {"query": "x"}
    assert not adapter.pending_steps and not adapter.start_times
    kv.end_task(task_id)
    kv.runner.flush()
    assert [step["kind"] for step in sink.steps if step["kind"].startswith("step.")] == []
    kv.runner.stop()


def test_emit_step_stores_the_step_that_build_step_returns():
    adapter, kv, _ = _adapter()
    task_id = kv.start_task()
    context = {"event": "on_tool_start", "name": "lookup", "task_id": task_id, "call_id": "call-1"}

    built = adapter.build_step(context, {"query": "x"}, "run-1")
    adapter.emit_step(context, {"query": "x"}, "run-1")

    stored = adapter.pending_steps["run-1"]
    assert stored.model_dump(exclude={"action_id", "timestamp"}) == built.model_dump(exclude={"action_id", "timestamp"})
    adapter.record_step("run-1", output={"status": "success"})
    kv.end_task(task_id)
    kv.runner.stop()
