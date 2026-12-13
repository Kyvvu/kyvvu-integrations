"""Agent profile fields retain the existing registration wire values."""

from __future__ import annotations

from typing import Any

import pytest

import kyvvu_engine
from kyvvu.schemas import AgentRegistrationPayload


@pytest.mark.parametrize(
    ("maintainer_id", "store_metadata", "declared_tools"),
    [
        (None, False, None),
        ("maintainer@example.test", True, ["search", "summarize"]),
    ],
    ids=["default-storage-and-maintainer", "explicit-maintainer-and-tools"],
)
def test_profile_fields_match_the_existing_registration_payload(
    maintainer_id: str | None, store_metadata: bool, declared_tools: list[str] | None,
) -> None:
    assert "AgentProfile" in kyvvu_engine.__all__, "AgentProfile must be public in kyvvu_engine"
    profile_type: Any = kyvvu_engine.AgentProfile
    profile = profile_type(
        name="Research assistant",
        purpose="Find cited answers",
        owner_id="owner@example.test",
        maintainer_id=maintainer_id,
        description="Reads public documents",
        declared_tools=declared_tools,
        metadata={"team": "research", "limits": {"daily": 10}},
        store_metadata=store_metadata,
    )
    existing = AgentRegistrationPayload(
        agent_key="research-agent",
        name="Research assistant",
        purpose="Find cited answers",
        owner_id="owner@example.test",
        maintainer_id=maintainer_id,
        environment="staging",
        risk_classification="limited",
        description="Reads public documents",
        declared_tools=declared_tools,
        metadata={"team": "research", "limits": {"daily": 10}},
        store_metadata=store_metadata,
    )

    profile_fields = profile.model_dump()
    # Engine 2.0.1 added risk_classification to the profile. The decorator does
    # not set it there: it passes its own classification to register_agent,
    # so the profile's stays None and every other field keeps its wire value.
    assert set(profile_fields) == {
        "name", "purpose", "owner_id", "maintainer_id", "description",
        "risk_classification", "declared_tools", "metadata", "store_metadata",
    }
    assert profile_fields.pop("risk_classification") is None
    legacy_body = existing.to_dict()
    assert profile_fields == {key: legacy_body.get(key) for key in profile_fields}
