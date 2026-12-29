"""``Kyvvu.peek_step()`` asks the policies about a step without recording it."""
from kyvvu import ActionKind, Kyvvu
from kyvvu_engine import Behavior
from kyvvu_integration_tests.recovery import Sink

NO_EXEC = {
    "name": "no exec", "rule_type": "not", "severity": "critical", "enforcement_point": "step_execution",
    "params": {"condition": {"rule_type": "current_is", "params": {"kind": "step.exec"}}},
}


def test_peek_returns_the_decision_and_records_nothing():
    kv = Kyvvu(agent_id="peek", api_key="", log_location="none", policies=[NO_EXEC])
    sink = Sink()
    kv.runner._exporters.append(sink)
    try:
        task_id = kv.start_task()
        context = kv.make_eval_context(kv.agent_id, task_id)
        blocked = Behavior(
            agent_id=kv.agent_id, task_id=task_id, action_id="a", kind=ActionKind.step_exec, step_name="shell",
            properties={"call_id": "call-1"},
        )
        allowed = blocked.model_copy(update={"kind": ActionKind.step_model, "step_name": "model"})

        for _ in range(2):
            result = kv.peek_step(blocked, context)
            assert result.action.value == "block"
            assert [policy.name for policy in result.policies if policy.violated] == ["no exec"]
        assert kv.peek_step(allowed, context).action.value == "allow"
        assert task_id not in kv._hard_blocks and not kv._call_ids.get(task_id)

        # The same call can still be evaluated: the peek did not use its call_id or action_id.
        kv.step(ActionKind.step_model)(lambda: "ok")()
        kv.end_task()
        assert [step["kind"] for step in sink.steps] == ["task.start", "step.model", "task.end"]
    finally:
        kv.runner.stop()
