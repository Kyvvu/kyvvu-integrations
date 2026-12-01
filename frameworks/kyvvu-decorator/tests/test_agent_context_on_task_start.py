"""Agent identity is carried on task.start before policy evaluation."""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

import kyvvu
from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.schemas import Action, ActionKind, EvalResult, PolicyResult
from tests.registration_adapter import registration_reply


def _client(**kwargs: object) -> Kyvvu:
    client = Kyvvu(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="context-agent",
        agent_id="agent-1",
        risk_classification="high",
        **kwargs,
    )
    client._runner = MagicMock()
    return client


def _recorded(client: Kyvvu) -> list[object]:
    return [call.args[0] for call in client.runner.record.call_args_list]


def test_task_start_policy_sees_resolved_agent_context(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    client = _client()

    client.start_task("task-1")

    evaluated = client.runner.evaluate.call_args.args[0]
    recorded = _recorded(client)[0]
    expected = {"risk_classification": "high", "environment": "production"}
    assert evaluated.properties["agent"] == expected
    assert recorded.properties["agent"] == expected


def test_agent_version_and_framework_are_declared_on_task_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    client = _client(agent_version="git:9f2ac1", framework="custom-agent")

    client.start_task("task-1")

    expected = {
        "risk_classification": "high",
        "environment": "production",
        "version": "git:9f2ac1",
        "framework": "custom-agent",
    }
    evaluated = client.runner.evaluate.call_args.args[0]
    recorded = _recorded(client)[0]
    assert evaluated.properties["agent"] == expected
    assert recorded.properties["agent"] == expected


@pytest.mark.parametrize("store_metadata", [False, True])
def test_purpose_is_sent_only_when_registration_stores_metadata(
    store_metadata: bool, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    client = Kyvvu(
        api_url="http://test", api_key="KvKey-test", agent_key="context-agent",
    )
    client._runner = MagicMock()
    response = {"agent_id": "agent-1", "agent_key": "context-agent"}
    with registration_reply(response):
        client.register_agent(
            name="Context agent",
            purpose="Handle customer support requests",
            store_metadata=store_metadata,
        )

    client.start_task("task-1")

    evaluated = client.runner.evaluate.call_args.args[0]
    recorded = _recorded(client)[0]
    for start in (evaluated, recorded):
        assert start.properties["agent"]["environment"] == "production"
        if store_metadata:
            assert start.properties["agent"]["purpose"] == "Handle customer support requests"
        else:
            assert "purpose" not in start.properties["agent"]


def test_blocked_start_is_plain_start_then_error_with_block_reason() -> None:
    client = _client()
    blocked = KyvvuBlockedError(
        EvalResult(
            action=Action.block,
            risk_score=1.0,
            policies=[PolicyResult(
                policy_id=1, name="deny-start", severity="critical", violated=True,
            )],
        ),
        step_name="task.start",
    )
    client.runner.evaluate.side_effect = blocked

    with pytest.raises(KyvvuBlockedError):
        client.start_task("task-1")

    start, error = _recorded(client)
    assert [start.kind, error.kind] == [ActionKind.task_start, ActionKind.task_error]
    assert start.properties["agent"]["risk_classification"] == "high"
    assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()
    assert error.properties["task"]["error_type"] == "blocked"
    assert str(blocked) in error.properties["task"]["error"]
    assert "status" not in error.properties["task"]
    client.runner.end_task.assert_called_once_with("task-1")


def test_decorator_start_does_not_copy_task_name_or_description() -> None:
    client = _client()

    @client.step(ActionKind.task_start)
    def begin(task_name: str, description: str) -> None:
        pass

    begin("support", "Handle a support ticket")

    evaluated = client.runner.evaluate.call_args.args[0]
    recorded = _recorded(client)[0]
    for start in (evaluated, recorded):
        assert start.kind == ActionKind.task_start
        assert start.properties["agent"]["risk_classification"] == "high"
        assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()


def test_all_task_markers_omit_redundant_task_fields() -> None:
    client = _client()
    client.start_task("task-1")
    client.idle_task("task-1")
    client.end_task("task-1")
    client.start_task("task-2")
    client.error_task("task-2", error=RuntimeError("failed"))

    markers = _recorded(client)
    assert [marker.kind for marker in markers] == [
        ActionKind.task_start, ActionKind.task_idle, ActionKind.task_end,
        ActionKind.task_start, ActionKind.task_error,
    ]
    for marker in markers:
        assert not {"status", "name", "description"} & marker.properties.get("task", {}).keys()


def test_adhoc_task_start_presents_agent_context_to_policy(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    client = _client()
    client.add_step(ActionKind.task_start, task_id="task-1")

    evaluated = client.runner.evaluate.call_args.args[0]
    recorded = _recorded(client)[0]
    for start in (evaluated, recorded):
        assert start.kind == ActionKind.task_start
        assert start.properties["agent"] == {
            "risk_classification": "high", "environment": "production",
        }
        assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()


def test_removed_enrich_helper_is_not_public_or_importable() -> None:
    from kyvvu import core

    assert "enrich" not in kyvvu.__all__
    assert not hasattr(kyvvu, "enrich")
    assert not hasattr(core, "enrich")
