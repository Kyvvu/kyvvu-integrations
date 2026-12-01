"""Framework callbacks include their identity on the task.start they open."""

from __future__ import annotations

from unittest.mock import MagicMock
from uuid import uuid4

import pytest

from kyvvu import Kyvvu
from kyvvu_langgraph import KyvvuLangGraphHandler
from kyvvu.schemas import ActionKind


@pytest.mark.parametrize(
    ("handler_type", "framework"),
    [
        (KyvvuLangGraphHandler, "langgraph"),
    ],
)
def test_chain_start_presents_framework_and_agent_context_to_policy(
    handler_type: type, framework: str,
) -> None:
    client = Kyvvu(
        api_url="http://test", api_key="KvKey-test", agent_key="framework-agent",
        agent_id="agent-1", environment="staging", risk_classification="limited",
    )
    client._runner = MagicMock()
    handler = handler_type(client)

    handler.on_chain_start({"name": "Support agent"}, {}, run_id=uuid4())

    evaluated = client.runner.evaluate.call_args_list[0].args[0]
    recorded = client.runner.record.call_args_list[0].args[0]
    for start in (evaluated, recorded):
        assert start.kind == ActionKind.task_start
        assert start.properties["agent"] == {
            "risk_classification": "limited",
            "environment": "staging",
            "framework": framework,
        }
        assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()


@pytest.mark.parametrize("handler_type", [KyvvuLangGraphHandler])
@pytest.mark.parametrize("ending", [ActionKind.task_end, ActionKind.task_error])
def test_chain_end_and_error_omit_redundant_task_fields(
    handler_type: type, ending: ActionKind,
) -> None:
    client = Kyvvu(agent_id="agent-1")
    client._runner = MagicMock()
    handler = handler_type(client)
    run_id = uuid4()
    handler.on_chain_start({"name": "Support agent"}, {}, run_id=run_id)

    if ending == ActionKind.task_end:
        handler.on_chain_end({}, run_id=run_id)
    else:
        handler.on_chain_error(RuntimeError("chain failed"), run_id=run_id)

    evaluated = [call.args[0] for call in client.runner.evaluate.call_args_list]
    recorded = [call.args[0] for call in client.runner.record.call_args_list]
    for markers in (evaluated, recorded):
        boundary = next(marker for marker in markers if marker.kind == ending)
        assert not {"status", "name", "description"} & boundary.properties.get("task", {}).keys()
