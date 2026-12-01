"""A manifest assigned to a running agent applies without re-registration (#772).

The client registers once. When a later policy fetch changes the agent's
``agent_registration`` policies, the runner re-evaluates the registration the
client sent: a critical violation blocks every following step until a fetch
clears it, a high one files a registration incident and steps continue.
"""
from __future__ import annotations

import warnings
from typing import Any, Iterator
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuBlockedError
from kyvvu_engine.io.settings import KyvvuSettings
from tests.registration_adapter import registration_reply


def _policy(pid: int, name: str, field: str, severity: str, point: str = "agent_registration") -> dict[str, Any]:
    return {
        "id": pid,
        "name": name,
        "enforcement_point": point,
        "rule_type": "field_not_empty",
        "params": {"field": field},
        "severity": severity,
        "enabled": True,
    }


SET_A = [
    _policy(1, "purpose required", "purpose", "medium"),
    _policy(2, "prompt required", "input.prompt", "low", point="step_execution"),
]
OWNER_CRITICAL = _policy(3, "owner required", "owner_id", "critical")
OWNER_HIGH = _policy(3, "owner required", "owner_id", "high")


@pytest.fixture
def kv() -> Iterator[Kyvvu]:
    client = Kyvvu(settings=KyvvuSettings(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="mail-bot",
        log_location="none",
        incident_location="none",
        sweep_enabled=False,
    ))
    yield client
    if client._runner is not None:
        client._runner.stop()


def _register(kv: Kyvvu) -> None:
    with (
        registration_reply({"agent_id": "agent_mail_bot", "agent_key": "mail-bot"}),
        patch.object(kv.runner._platform, "_fetch_policy_pages", return_value=(list(SET_A), None, "")),
    ):
        kv.register_agent(name="Mail assistant", purpose="Drafts replies to customer mail")


def _refresh(kv: Kyvvu, policies: list[dict[str, Any]]) -> None:
    """Answer the next policy fetch with *policies*, as the refresh thread would."""
    with patch.object(kv.runner._platform, "_fetch_policy_pages", return_value=(list(policies), None, "")):
        kv.runner.fetch_policies()


def _run_task(kv: Kyvvu) -> str:
    @kv.step(kind="step.model")
    def draft_reply(prompt: str) -> str:
        return f"re: {prompt}"

    task_id = kv.start_task()
    try:
        return draft_reply(prompt="hello")
    finally:
        kv.end_task(task_id)


def test_a_critical_registration_policy_assigned_later_blocks_steps(kv: Kyvvu) -> None:
    _register(kv)
    assert _run_task(kv) == "re: hello"

    _refresh(kv, [*SET_A, OWNER_CRITICAL])
    with pytest.raises(KyvvuBlockedError, match="owner required"):
        _run_task(kv)
    status = kv.policy_status()
    assert status.registration_blocked is True
    assert status.registration_blocked_by == ["owner required"]

    _refresh(kv, SET_A)
    assert _run_task(kv) == "re: hello"
    assert kv.policy_status().registration_blocked is False


def test_a_high_registration_policy_assigned_later_files_an_incident(kv: Kyvvu) -> None:
    _register(kv)
    incidents: list[dict[str, Any]] = []
    with patch.object(kv.runner, "report_incident", side_effect=incidents.append):
        _refresh(kv, [*SET_A, OWNER_HIGH])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            assert _run_task(kv) == "re: hello"
    registration = [i for i in incidents if i["enforcement_point"] == "agent_registration"]
    assert len(registration) == 1
    assert registration[0]["action"] == "warn"
    assert registration[0]["violations"][0]["policy_name"] == "owner required"
    assert kv.policy_status().registration_blocked is False


def test_the_registration_is_evaluated_once_until_its_policies_change(kv: Kyvvu) -> None:
    engine_eval = MagicMock(wraps=kv.runner._engine.evaluate_registration)
    with patch.object(kv.runner._engine, "evaluate_registration", engine_eval):
        _register(kv)
        _run_task(kv)
        _refresh(kv, SET_A)
        _run_task(kv)
        assert engine_eval.call_count == 1
        _refresh(kv, [*SET_A, OWNER_HIGH])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            _run_task(kv)
        assert engine_eval.call_count == 2
