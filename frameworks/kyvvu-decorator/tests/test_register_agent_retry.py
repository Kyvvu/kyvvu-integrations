"""The decorator integration uses PlatformClient caching, retries, and stale registration answers."""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import KyvvuAPIError, KyvvuBlockedError, KyvvuKeyRevokedError, KyvvuRateLimitError
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient
from kyvvu_engine.io.disk_cache import write_disk_cache
from kyvvu_engine.io.platform import (
    KyvvuAPIError as PlatformAPIError,
    KyvvuKeyRevokedError as PlatformKeyRevokedError,
    KyvvuRateLimitError as PlatformRateLimitError,
    KyvvuTimeoutError as PlatformTimeoutError,
)

_TEST_API_KEY = "KvKey-test"
_RESPONSE = {"agent_id": "ag_cached", "agent_key": "my-bot"}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))


def _make_kv(*, ttl: float | None = None, api_key: str = _TEST_API_KEY) -> Kyvvu:
    settings = KyvvuSettings(
        api_url="http://test", api_key=api_key, agent_key="my-bot",
        registration_ttl=ttl,
    )
    kv = Kyvvu(settings=settings)
    kv._runner = MagicMock()
    return kv


def _seed_cache(name: str = "Bot", *, api_key: str = _TEST_API_KEY) -> None:
    settings = KyvvuSettings(api_url="http://test", api_key=api_key, agent_key="my-bot")
    with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE):
        # The registration the decorator integration sends: Kyvvu() classifies minimal by default.
        PlatformClient(settings).register_agent(
            AgentProfile(name=name, metadata={"integration": "decorator"}), risk_classification="minimal",
        )


class TestCacheHit:
    def test_cache_hit_skips_http(self) -> None:
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            _make_kv().register_agent(name="Bot")
            kv = _make_kv()
            result = kv.register_agent(name="Bot")
        post.assert_called_once()
        assert kv.agent_id == "ag_cached"
        assert result == _RESPONSE
        kv._runner.evaluate_registration.assert_called_once()

    def test_cache_miss_calls_http(self) -> None:
        replies = [_RESPONSE, {"agent_id": "ag_new", "agent_key": "my-bot"}]
        with patch.object(PlatformClient, "_post_once", side_effect=replies) as post:
            _make_kv().register_agent(name="Bot")
            kv = _make_kv()
            kv.register_agent(name="Changed Bot")
        assert post.call_count == 2
        assert kv.agent_id == "ag_new"


class TestRetryBehavior:
    def test_retry_on_5xx(self) -> None:
        kv = _make_kv()
        error = PlatformAPIError("register_agent failed (HTTP 500): error", 500)
        with (
            patch.object(PlatformClient, "_post_once", side_effect=[error, error, _RESPONSE]) as post,
            patch("time.sleep") as sleep,
        ):
            kv.register_agent(name="Bot")
        assert post.call_count == 3
        assert kv.agent_id == "ag_cached"
        assert sleep.call_count == 2
        sleep.assert_any_call(1)
        sleep.assert_any_call(3)

    @pytest.mark.parametrize("error", [
        PlatformTimeoutError("register_agent timed out"),
        PlatformAPIError("register_agent connection error: Connection refused"),
    ])
    def test_retry_on_transport_error(self, error: PlatformAPIError) -> None:
        kv = _make_kv()
        with (
            patch.object(PlatformClient, "_post_once", side_effect=[error, _RESPONSE]) as post,
            patch("time.sleep"),
        ):
            kv.register_agent(name="Bot")
        assert post.call_count == 2
        assert kv.agent_id == "ag_cached"

    @pytest.mark.parametrize("error, expected", [
        (PlatformKeyRevokedError("API key revoked or rejected: revoked"), KyvvuKeyRevokedError),
        (PlatformRateLimitError("Rate limit exceeded: slow", 60), KyvvuRateLimitError),
    ])
    def test_no_retry_on_refusal(self, error: PlatformAPIError, expected: type[Exception]) -> None:
        kv = _make_kv()
        with patch.object(PlatformClient, "_post_once", side_effect=error) as post:
            with pytest.raises(expected):
                kv.register_agent(name="Bot")
        post.assert_called_once()


class TestStaleFallback:
    def test_stale_cache_used_after_retries_exhausted(self) -> None:
        _seed_cache()
        kv = _make_kv(ttl=0)
        error = PlatformAPIError("register_agent failed (HTTP 500): err", 500)
        with (
            patch.object(PlatformClient, "_post_once", side_effect=error) as post,
            patch("time.sleep"),
        ):
            result = kv.register_agent(name="Bot")
        assert post.call_count == 3
        assert kv.agent_id == "ag_cached"
        assert result == _RESPONSE
        kv._runner.evaluate_registration.assert_called_once()
        agent_data, context = kv._runner.evaluate_registration.call_args.args
        assert agent_data["agent_id"] == "ag_cached"
        assert agent_data["name"] == "Bot"
        assert context.agent_id == "ag_cached"

    @pytest.mark.parametrize("name, blocked", [("", True), ("Compliant Bot", False)])
    def test_stale_registration_enforces_cached_policy(
        self, tmp_path: Path, name: str, blocked: bool,
    ) -> None:
        policy_cache = tmp_path / "policies.json"
        write_disk_cache(str(policy_cache), [{
            "id": 1, "name": "agent must have a name",
            "enforcement_point": "agent_registration", "rule_type": "field_not_empty",
            "params": {"field": "name"}, "severity": "critical", "enabled": True,
        }])
        _seed_cache(name)
        settings = KyvvuSettings(
            api_url="http://test", api_key=_TEST_API_KEY, agent_key="my-bot",
            registration_ttl=0, policy_cache_path=str(policy_cache),
            log_location="none", incident_location="none", sweep_enabled=False,
        )
        kv = Kyvvu(settings=settings)
        with (
            patch.object(PlatformClient, "_post_once", side_effect=PlatformAPIError("offline")),
            patch("time.sleep"),
            patch.object(kv.runner, "evaluate_registration", wraps=kv.runner.evaluate_registration) as evaluate,
        ):
            if blocked:
                with pytest.raises(KyvvuBlockedError, match="agent must have a name"):
                    kv.register_agent(name=name)
            else:
                assert kv.register_agent(name=name) == _RESPONSE
        evaluate.assert_called_once()
        agent_data, context = evaluate.call_args.args
        assert agent_data["agent_id"] == "ag_cached"
        assert agent_data["name"] == name
        assert context.agent_id == "ag_cached"
        kv.runner.stop()

    def test_no_cache_raises_after_retries(self) -> None:
        kv = _make_kv()
        error = PlatformAPIError("register_agent failed (HTTP 500): err", 500)
        with (
            patch.object(PlatformClient, "_post_once", side_effect=error) as post,
            patch("time.sleep"),
        ):
            with pytest.raises(KyvvuAPIError) as raised:
                kv.register_agent(name="Bot")
        assert raised.value.status_code == 500
        assert post.call_count == 3

    def test_stale_fallback_not_used_for_401(self) -> None:
        _seed_cache()
        kv = _make_kv(ttl=0)
        with patch.object(
            PlatformClient, "_post_once",
            side_effect=PlatformKeyRevokedError("API key revoked or rejected: revoked"),
        ) as post:
            with pytest.raises(KyvvuKeyRevokedError):
                kv.register_agent(name="Bot")
        post.assert_called_once()
        assert kv.agent_id is None

    def test_rotated_key_does_not_reuse_previous_credentials_cache(self) -> None:
        _seed_cache()
        kv = _make_kv(api_key="KvKey-rotated")
        with (
            patch.object(PlatformClient, "_post_once", side_effect=PlatformAPIError("offline")),
            patch("time.sleep"),
        ):
            with pytest.raises(KyvvuAPIError):
                kv.register_agent(name="Bot")
        assert kv.agent_id is None


class TestCacheWrite:
    def test_successful_registration_writes_cache(self, tmp_path: Path) -> None:
        kv = _make_kv()
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE):
            kv.register_agent(name="Bot")
        cache = json.loads((tmp_path / ".kyvvu" / "registrations" / "my-bot.json").read_text())
        assert cache["agent_id"] == "ag_cached"
        assert cache["api_url"] == "http://test"
        assert cache["response"] == _RESPONSE

    def test_cache_write_failure_does_not_break_registration(self) -> None:
        kv = _make_kv()
        with (
            patch.object(PlatformClient, "_post_once", return_value=_RESPONSE),
            patch("kyvvu_engine.io.platform.os.replace", side_effect=OSError("disk full")),
        ):
            assert kv.register_agent(name="Bot") == _RESPONSE
        assert kv.agent_id == "ag_cached"


class TestTTL:
    def test_expired_ttl_triggers_http(self) -> None:
        replies = [_RESPONSE, {"agent_id": "ag_new", "agent_key": "my-bot"}]
        with patch.object(PlatformClient, "_post_once", side_effect=replies) as post:
            _make_kv().register_agent(name="Bot")
            kv = _make_kv(ttl=0)
            kv.register_agent(name="Bot")
        assert post.call_count == 2
        assert kv.agent_id == "ag_new"


class TestRetryGuard:
    def test_retry_stops_after_three_attempts(self) -> None:
        kv = _make_kv()
        with (
            patch.object(PlatformClient, "_post_once", side_effect=PlatformAPIError("offline")) as post,
            patch("time.sleep"),
        ):
            with pytest.raises(KyvvuAPIError):
                kv.register_agent(name="Bot")
        assert post.call_count == 3
