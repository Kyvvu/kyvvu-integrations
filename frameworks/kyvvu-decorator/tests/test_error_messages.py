"""Tests verifying top-5 error paths produce clear, actionable messages.

These are unit tests — they test exception construction and message
formatting, not live API calls.
"""

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.exceptions import KyvvuConfigError
from kyvvu_engine.schemas import Action, EvalResult, PolicyResult


class TestMissingApiKey:
    """Test 2: Missing API key raises KyvvuConfigError."""

    def test_register_agent_without_api_key(self):
        """register_agent() with no api_key raises KyvvuConfigError mentioning api_key."""
        kv = Kyvvu(
            api_url="https://platform.kyvvu.com",
            api_key="",
            agent_key="test-bot",
        )
        with pytest.raises(KyvvuConfigError, match="api_key"):
            kv.register_agent(name="Test")


class TestMissingApiUrl:
    """Test 3: Missing API URL raises KyvvuConfigError."""

    def test_register_agent_without_api_url(self):
        """register_agent() with no api_url raises KyvvuConfigError mentioning api_url."""
        kv = Kyvvu(api_url="", api_key="KvKey-test", agent_key="test-bot")
        with pytest.raises(KyvvuConfigError, match="api_url"):
            kv.register_agent(name="Test")


class TestBlockedErrorMessage:
    """Test 4: KyvvuBlockedError includes policy name and severity."""

    def test_blocked_error_contains_policy_name(self):
        """KyvvuBlockedError str includes the violated policy name."""
        result = EvalResult(
            risk_score=1.0,
            action=Action.block,
            policies=[
                PolicyResult(
                    policy_id=1,
                    name="Code execution requires a preceding gate",
                    severity="critical",
                    violated=True,
                ),
            ],
        )
        err = KyvvuBlockedError(result, step_name="run_script")
        msg = str(err)
        assert "Code execution requires a preceding gate" in msg
        assert "run_script" in msg

    def test_blocked_error_risk_score(self):
        """KyvvuBlockedError str includes the risk score."""
        result = EvalResult(
            risk_score=0.75,
            action=Action.block,
            policies=[
                PolicyResult(
                    policy_id=2,
                    name="Rate limit exceeded",
                    severity="high",
                    violated=True,
                ),
            ],
        )
        err = KyvvuBlockedError(result)
        msg = str(err)
        assert "0.75" in msg
        assert "Rate limit exceeded" in msg

    def test_blocked_error_exposes_result(self):
        """KyvvuBlockedError.result gives access to full EvalResult."""
        result = EvalResult(
            risk_score=1.0,
            action=Action.block,
            policies=[
                PolicyResult(
                    policy_id=1,
                    name="Test policy",
                    severity="critical",
                    violated=True,
                ),
            ],
        )
        err = KyvvuBlockedError(result)
        assert err.result.action == Action.block
        assert err.result.policies[0].severity == "critical"
