"""Template completion fields apply after successful calls, never at preflight."""
import asyncio

import pytest
from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings
from kyvvu.templates import load


@pytest.mark.parametrize("asynchronous", [False, True])
@pytest.mark.parametrize("status", ["received", "success"])
@pytest.mark.parametrize("fails", [False, True])
def test_inbound_message_records_template_completion(asynchronous, status, fails):
    template = load("decorator").overlay({"rules": [{
        "id": "receipt", "match": {"kind": "step.message", "verb": "GET"},
        "behavior": {"kind": "step.message", "verb": "GET", "step_name": "receive",
                     "output": {"status": status}},
    }]}, extend=True)
    kv = Kyvvu(agent_id="agent", template=template,
               settings=KyvvuSettings(policies=[], log_location="none"))
    recorded = []
    evaluated = []
    original = kv.runner.record
    evaluate = kv.runner.evaluate

    def preflight(action, context=None):
        evaluated.append(action)
        return evaluate(action, context)

    def record(action, context=None):
        recorded.append(action)
        return original(action, context)

    kv.runner.record = record
    kv.runner.evaluate = preflight
    try:
        kv.start_task()

        def receive():
            if fails:
                raise RuntimeError("receipt failed")
            return "hello"

        async def receive_async():
            return receive()

        operation = kv.step("step.message", "GET")(receive_async if asynchronous else receive)
        def perform():
            return asyncio.run(operation()) if asynchronous else operation()

        if fails:
            with pytest.raises(RuntimeError, match="receipt failed"):
                perform()
        else:
            assert perform() == "hello"
        message = next(action for action in recorded if action.kind.value == "step.message")
        assert message.output["status"] == ("failed" if fails else status)
        if not fails:
            assert message.output["result"] == "hello"
        assert all(action.output is None for action in evaluated)
        kv.end_task()
    finally:
        kv.runner.stop()
