"""Registration checks use local metadata even when the API does not store it."""
from __future__ import annotations

import json
import warnings
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu_engine import PlatformClient
from kyvvu import Kyvvu
from tests.example_policies import EXAMPLE_POLICY_COUNT, load_example_policies
from kyvvu_engine.io.settings import KyvvuSettings
from tests.registration_adapter import registration_reply


_NAME = "Customer order research and support assistant"
_OWNER = "customer-operations@example.com"
_PURPOSE = "Research orders and explain their status to support staff"
_DESCRIPTION = "Handles internal support questions about orders"
_METADATA = {"team": "support"}
_HIDDEN_FIELDS = (
    "name", "purpose", "owner_id", "maintainer_id", "description", "metadata",
)


@pytest.fixture
def client() -> Kyvvu:
    settings = KyvvuSettings(
        api_url="http://test",
        api_key="KvKey-test",
        agent_key="order-research",
        policies=load_example_policies(),
        explicit_fields=frozenset({"policies"}),
        log_location="none",
        incident_location="none",
        sweep_enabled=False,
    )
    kv = Kyvvu(settings=settings, declared_tools=["lookup_order"])
    yield kv
    if kv._runner is not None:
        kv._runner.stop()


def _registration_response(purpose: str, store_metadata: bool) -> dict[str, Any]:
    response = {
        "agent_id": "agent_order_research",
        "agent_key": "order-research",
        "name": None,
        "purpose": None,
        "owner_id": None,
        "maintainer_id": None,
        "description": None,
        "metadata": None,
        "store_metadata": False,
        "risk_classification": "minimal",
        "declared_tools": ["lookup_order"],
    }
    if store_metadata:
        response.update({
            "name": _NAME,
            "purpose": purpose,
            "owner_id": _OWNER,
            "description": _DESCRIPTION,
            "metadata": _METADATA,
            "store_metadata": True,
        })
    return response


def _register_and_capture(
    kv: Kyvvu,
    path: str,
    purpose: str,
    *,
    store_metadata: bool = False,
    cached_response: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]]:
    """Use a platform-shaped API response on fresh, cached, and stale paths."""
    response = cached_response or _registration_response(purpose, store_metadata)
    incidents: list[dict[str, Any]] = []
    runner = kv.runner

    with (
        registration_reply(
            response, source={"fresh": "platform", "cached": "cache", "stale": "stale_cache"}[path],
        ) as post,
        patch.object(runner, "evaluate_registration", wraps=runner.evaluate_registration) as evaluate,
        patch.object(runner, "report_incident", side_effect=incidents.append),
        patch.object(PlatformClient, "_fetch_policy_pages", return_value=(kv._settings.policies, None, None)),
        warnings.catch_warnings(),
    ):
        warnings.simplefilter("ignore", UserWarning)
        result = kv.register_agent(
            name=_NAME,
            purpose=purpose,
            owner_id=_OWNER,
            description=_DESCRIPTION,
            metadata=_METADATA,
            store_metadata=store_metadata,
        )

    post.assert_called_once()
    assert result == response
    if not store_metadata and cached_response is None:
        assert all(result[field] is None for field in _HIDDEN_FIELDS)
    evaluate.assert_called_once()
    agent_data, context = evaluate.call_args.args
    assert context.agent_id == response["agent_id"]
    assert runner.policy_count() == EXAMPLE_POLICY_COUNT
    return agent_data, response, incidents


@pytest.mark.parametrize("path", ["fresh", "cached", "stale"])
def test_redacted_registration_is_evaluated_against_the_agent_metadata(
    client: Kyvvu, path: str,
) -> None:
    assert len(_NAME) >= 30
    assert len(_OWNER) >= 30
    assert len(_PURPOSE) >= 30
    agent_data, response, incidents = _register_and_capture(client, path, _PURPOSE)

    assert agent_data["agent_id"] == response["agent_id"]
    assert agent_data["name"] == _NAME
    assert agent_data["purpose"] == _PURPOSE
    assert agent_data["owner_id"] == _OWNER
    assert agent_data["description"] == _DESCRIPTION
    assert agent_data["metadata"] == {"integration": "decorator", **_METADATA}
    assert incidents == []


@pytest.mark.parametrize("path", ["cached", "stale"])
def test_cached_registration_uses_the_current_metadata_for_policy_evaluation(
    client: Kyvvu, path: str,
) -> None:
    previous_response = _registration_response("bot", store_metadata=True)
    previous_response.update({
        "name": "Former agent with a different name",
        "owner_id": "former-owner@example.com",
        "description": "Old registration details",
        "metadata": {"team": "previous"},
    })

    agent_data, response, incidents = _register_and_capture(
        client, path, _PURPOSE, cached_response=previous_response,
    )

    assert response["purpose"] == "bot"
    assert agent_data["name"] == _NAME
    assert agent_data["purpose"] == _PURPOSE
    assert agent_data["owner_id"] == _OWNER
    assert agent_data["description"] == _DESCRIPTION
    assert agent_data["metadata"] == {"integration": "decorator", **_METADATA}
    assert incidents == []


@pytest.mark.parametrize("path", ["fresh", "cached", "stale"])
def test_registration_preserves_response_risk_classification_for_policy_evaluation(
    client: Kyvvu, path: str,
) -> None:
    response = _registration_response(_PURPOSE, store_metadata=False)
    response["risk_classification"] = "high"

    agent_data, _, incidents = _register_and_capture(
        client, path, _PURPOSE, cached_response=response,
    )

    assert client._risk_classification == "minimal"
    assert agent_data["risk_classification"] == "high"
    assert agent_data["purpose"] == _PURPOSE
    assert incidents == []


@pytest.mark.parametrize("path", ["fresh", "cached", "stale"])
def test_short_purpose_incident_redacts_its_value_when_metadata_is_not_stored(
    client: Kyvvu, path: str,
) -> None:
    _, _, stored_incidents = _register_and_capture(
        client, path, "bot", store_metadata=True,
    )
    assert len(stored_incidents) == 1
    assert {item["policy_name"] for item in stored_incidents[0]["violations"]} == {
        "Agent must declare a substantive purpose",
        "Agent purpose must be substantive",
    }

    agent_data, _, incidents = _register_and_capture(client, path, "bot")

    assert agent_data["purpose"] == "bot"
    assert len(incidents) == 1
    incident = incidents[0]
    assert incident["enforcement_point"] == "agent_registration"
    assert {item["policy_name"] for item in incident["violations"]} == {
        "Agent must declare a substantive purpose",
        "Agent purpose must be substantive",
    }
    assert "bot" not in json.dumps(
        [item["details"] for item in incident["violations"]],
        ensure_ascii=False,
    )
