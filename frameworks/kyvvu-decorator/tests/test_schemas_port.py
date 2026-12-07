"""the adapter contract — schemas port to (str, Enum) + Pydantic v2 AgentRegistrationPayload.

Covers the back-compat contract the port must preserve:
- Environment/RiskClassification are str-enums (members == their value).
- all() returns plain string values; is_valid() accepts str and members.
- AgentRegistrationPayload defers validation; validate() raises
  KyvvuValidationError (not pydantic.ValidationError).
- to_dict() output is byte-identical to the pre-port shape (canonical-hash
  and registration-cache stability) whether enum members or plain strings
  are passed in.
"""
from __future__ import annotations

import enum
import json

import pytest

from kyvvu.exceptions import KyvvuValidationError
from kyvvu.schemas import AgentRegistrationPayload, Environment, RiskClassification


class TestEnums:
    def test_environment_is_str_enum(self):
        assert issubclass(Environment, str)
        assert issubclass(Environment, enum.Enum)
        # Member compares equal to its string value (callers rely on this).
        assert Environment.PRODUCTION == "production"
        assert Environment.DEVELOPMENT == "development"
        assert Environment.QA == "qa"
        assert Environment.STAGING == "staging"

    def test_risk_is_str_enum(self):
        assert issubclass(RiskClassification, str)
        assert RiskClassification.HIGH == "high"
        assert RiskClassification.LIMITED == "limited"
        assert RiskClassification.MINIMAL == "minimal"
        assert RiskClassification.UNACCEPTABLE == "unacceptable"
        assert RiskClassification.UNCLASSIFIED == "unclassified"

    def test_all_returns_plain_strings(self):
        env_all = Environment.all()
        assert env_all == ["development", "qa", "staging", "production"]
        assert all(type(v) is str for v in env_all)
        risk_all = RiskClassification.all()
        assert risk_all == ["minimal", "limited", "high", "unacceptable", "unclassified"]
        assert all(type(v) is str for v in risk_all)

    def test_is_valid_accepts_str_and_member(self):
        assert Environment.is_valid("production")
        assert Environment.is_valid(Environment.PRODUCTION)
        assert not Environment.is_valid("bogus")
        assert RiskClassification.is_valid("high")
        assert RiskClassification.is_valid(RiskClassification.HIGH)
        assert not RiskClassification.is_valid("bogus")

    def test_member_serialises_as_bare_string(self):
        assert json.dumps({"e": Environment.PRODUCTION}) == '{"e": "production"}'


class TestPayloadValidation:
    def test_construction_is_deferred_lenient(self):
        # Invalid values are accepted at construction; only validate() enforces.
        p = AgentRegistrationPayload(agent_key="bot", environment="bogus")
        with pytest.raises(KyvvuValidationError, match="Invalid environment"):
            p.validate()

    def test_empty_agent_key_raises(self):
        p = AgentRegistrationPayload(agent_key="")
        with pytest.raises(KyvvuValidationError, match="agent_key is required"):
            p.validate()

    def test_bad_risk_raises_with_valid_list(self):
        p = AgentRegistrationPayload(agent_key="bot", risk_classification="ultra")
        with pytest.raises(KyvvuValidationError) as exc:
            p.validate()
        assert "ultra" in str(exc.value)
        assert "high" in str(exc.value)

    def test_valid_payload_passes(self):
        p = AgentRegistrationPayload(
            agent_key="bot",
            environment=Environment.PRODUCTION,
            risk_classification=RiskClassification.HIGH,
        )
        p.validate()  # no raise


class TestToDictStability:
    def test_to_dict_shape_and_defaults(self):
        p = AgentRegistrationPayload(agent_key="bot", owner_id="o@x.com")
        d = p.to_dict()
        # maintainer_id defaults to owner_id; metadata defaults to {}.
        assert d["maintainer_id"] == "o@x.com"
        assert d["metadata"] == {}
        assert d["environment"] == "production"
        assert d["store_metadata"] is False
        # declared_tools omitted when None.
        assert "declared_tools" not in d
        # Exact key set (order-independent), matching the pre-port shape.
        assert set(d) == {
            "agent_key", "name", "purpose", "owner_id", "risk_classification",
            "maintainer_id", "environment", "metadata", "description",
            "store_metadata",
        }

    def test_declared_tools_included_when_set(self):
        p = AgentRegistrationPayload(agent_key="bot", declared_tools=["a", "b"])
        assert p.to_dict()["declared_tools"] == ["a", "b"]

    def test_enum_and_string_inputs_produce_identical_dicts(self):
        """Passing enum members vs raw strings yields byte-identical JSON."""
        from_enum = AgentRegistrationPayload(
            agent_key="bot",
            environment=Environment.PRODUCTION,
            risk_classification=RiskClassification.HIGH,
        )
        from_str = AgentRegistrationPayload(
            agent_key="bot",
            environment="production",
            risk_classification="high",
        )
        je = json.dumps(from_enum.to_dict(), sort_keys=True, separators=(",", ":"))
        js = json.dumps(from_str.to_dict(), sort_keys=True, separators=(",", ":"))
        assert je == js
        # And the canonical hash is identical (cache stability).
        assert from_enum.canonical_hash() == from_str.canonical_hash()

    def test_to_dict_values_are_plain_json_serialisable(self):
        p = AgentRegistrationPayload(
            agent_key="bot", environment=Environment.PRODUCTION,
        )
        # Must not raise and must contain the bare value, not an enum repr.
        blob = json.dumps(p.to_dict())
        assert '"production"' in blob
        assert "Environment." not in blob
