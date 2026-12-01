"""``Kyvvu.registration_result`` exposes the last registration evaluation.

``register_agent`` returns the platform's response, and a *warn* outcome only
reaches ``warnings.warn`` and the incident sink, so a caller that wants to show
which registration policies warned had nothing to read. These tests pin the
attribute on every path that evaluates (fresh, cached, stale), on a block, and
its reset when a call fails before evaluating.
"""
from __future__ import annotations

import warnings
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu import Action, Kyvvu, KyvvuBlockedError
from kyvvu.exceptions import KyvvuAPIError
from kyvvu_engine.io.settings import KyvvuSettings
from kyvvu_engine.io.platform import KyvvuAPIError as PlatformAPIError, PlatformClient
from tests.registration_adapter import registration_reply

_WARN_POLICY = {
    "id": 1,
    "name": "Agent must name an owner",
    "enforcement_point": "agent_registration",
    "rule_type": "field_not_empty",
    "params": {"field": "owner_id"},
    "severity": "medium",
    "enabled": True,
}
_BLOCK_POLICY = {
    "id": 2,
    "name": "Agent must reference a change ticket",
    "enforcement_point": "agent_registration",
    "rule_type": "field_not_empty",
    "params": {"field": "metadata.change_ticket"},
    "severity": "critical",
    "enabled": True,
}
_RESPONSE = {"agent_id": "agent_registration_result", "agent_key": "registration-result"}


def _client(policies: list[dict[str, Any]]) -> Kyvvu:
    settings = KyvvuSettings(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="registration-result",
        policies=policies,
        explicit_fields=frozenset({"policies"}),
        log_location="none",
        incident_location="none",
        sweep_enabled=False,
    )
    return Kyvvu(settings=settings)


def _register(kv: Kyvvu, path: str, **kwargs: Any) -> dict[str, Any]:
    with (
        registration_reply(_RESPONSE, source={"fresh": "platform", "cached": "cache", "stale": "stale_cache"}[path]),
        patch.object(PlatformClient, "_fetch_policy_pages", return_value=(kv._settings.policies, None, None)),
        warnings.catch_warnings(),
    ):
        warnings.simplefilter("ignore", UserWarning)
        return kv.register_agent(name="Registration result", purpose="Shows its own outcome", **kwargs)


@pytest.fixture
def stop_runners() -> Any:
    clients: list[Kyvvu] = []
    yield clients.append
    for kv in clients:
        if kv._runner is not None:
            kv._runner.stop()


def test_it_is_none_before_any_registration() -> None:
    assert _client([_WARN_POLICY]).registration_result is None


@pytest.mark.parametrize("path", ["fresh", "cached", "stale"])
def test_a_warning_is_readable_after_registration(path: str, stop_runners: Any) -> None:
    kv = _client([_WARN_POLICY])
    stop_runners(kv)

    response = _register(kv, path)

    assert response == _RESPONSE
    result = kv.registration_result
    assert result is not None
    assert result.action is Action.warn
    assert [p.name for p in result.policies if p.violated] == ["Agent must name an owner"]


@pytest.mark.parametrize("path", ["fresh", "cached", "stale"])
def test_a_clean_registration_reads_allow(path: str, stop_runners: Any) -> None:
    kv = _client([_WARN_POLICY])
    stop_runners(kv)

    _register(kv, path, owner_id="owner@example.com")

    result = kv.registration_result
    assert result is not None
    assert result.action is Action.allow
    assert not [p for p in result.policies if p.violated]


def test_a_block_is_readable_and_is_the_exceptions_result(stop_runners: Any) -> None:
    kv = _client([_BLOCK_POLICY])
    stop_runners(kv)

    with pytest.raises(KyvvuBlockedError) as blocked:
        _register(kv, "fresh")

    assert kv.registration_result is blocked.value.result
    assert kv.registration_result.action is Action.block


def test_a_call_that_fails_before_evaluating_clears_the_previous_outcome(stop_runners: Any) -> None:
    kv = _client([_WARN_POLICY])
    stop_runners(kv)
    _register(kv, "fresh")
    assert kv.registration_result is not None

    with (
        patch.object(PlatformClient, "register_agent", side_effect=PlatformAPIError("down")),
        pytest.raises(KyvvuAPIError),
    ):
        kv.register_agent(name="Registration result")

    assert kv.registration_result is None
