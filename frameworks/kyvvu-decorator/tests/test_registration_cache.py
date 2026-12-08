"""The decorator integration registration adapter uses the engine's disk cache."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from kyvvu.schemas import AgentRegistrationPayload
from kyvvu_engine import AgentProfile, KyvvuSettings, PlatformClient, parse_ttl
from kyvvu_engine.io.platform import _CachedRegistration, _cache_path, _read_cache, _write_cache

_RESPONSE = {"agent_id": "ag_001", "agent_key": "bot"}


@pytest.fixture(autouse=True)
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))


def _client(*, api_url: str = "http://test", api_key: str = "KvKey-test", ttl: float | None = None) -> PlatformClient:
    return PlatformClient(KyvvuSettings(
        api_url=api_url, api_key=api_key, agent_key="bot", registration_ttl=ttl,
    ))


def _register(profile: AgentProfile | None = None) -> None:
    with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE):
        _client().register_agent(profile or AgentProfile(name="Bot"))


def _rewrite_timestamp(timestamp: datetime) -> None:
    path = _cache_path("bot")
    cache = json.loads(path.read_text())
    cache["registered_at"] = timestamp.isoformat()
    path.write_text(json.dumps(cache))


class TestComputePayloadHash:
    def test_deterministic(self) -> None:
        payload = AgentRegistrationPayload(agent_key="bot", name="Bot")
        assert payload.canonical_hash() == payload.canonical_hash()

    def test_key_order_irrelevant(self) -> None:
        first = AgentRegistrationPayload(agent_key="bot", metadata={"a": 1, "b": 2})
        second = AgentRegistrationPayload(agent_key="bot", metadata={"b": 2, "a": 1})
        assert first.canonical_hash() == second.canonical_hash()

    def test_different_values_different_hash(self) -> None:
        first = AgentRegistrationPayload(agent_key="bot-a")
        second = AgentRegistrationPayload(agent_key="bot-b")
        assert first.canonical_hash() != second.canonical_hash()

    def test_hash_format(self) -> None:
        value = AgentRegistrationPayload(agent_key="bot").canonical_hash()
        assert value.startswith("sha256:")
        assert len(value) == len("sha256:") + 64


class TestHashApiKey:
    def test_deterministic(self) -> None:
        _register()
        first = json.loads(_cache_path("bot").read_text())["api_key_hash"]
        _register()
        second = json.loads(_cache_path("bot").read_text())["api_key_hash"]
        assert first == second == hashlib.sha256(b"KvKey-test").hexdigest()

    def test_different_keys_different_hash(self) -> None:
        _register()
        first = json.loads(_cache_path("bot").read_text())["api_key_hash"]
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE):
            _client(api_key="KvKey-other").register_agent(AgentProfile(name="Bot"))
        second = json.loads(_cache_path("bot").read_text())["api_key_hash"]
        assert first != second

    def test_does_not_return_the_raw_key(self) -> None:
        _register()
        contents = _cache_path("bot").read_text()
        digest = json.loads(contents)["api_key_hash"]
        assert "KvKey-test" not in contents
        assert len(digest) == 64


class TestParseTtl:
    @pytest.mark.parametrize("value", [None, "", "   "])
    def test_unset_returns_none(self, value: str | None) -> None:
        assert parse_ttl(value) is None

    @pytest.mark.parametrize("value, seconds", [
        ("3600", 3600.0), ("60s", 60.0), ("30m", 1800.0),
        ("24h", 86400.0), ("7d", 604800.0), ("24H", 86400.0),
    ])
    def test_duration(self, value: str, seconds: float) -> None:
        assert parse_ttl(value) == seconds

    @pytest.mark.parametrize("value", ["abc", "xxh"])
    def test_invalid_raises_value_error(self, value: str) -> None:
        with pytest.raises(ValueError, match="Invalid TTL"):
            parse_ttl(value)


class TestWriteAndReadCache:
    def test_roundtrip(self) -> None:
        path = _cache_path("bot")
        cache = _CachedRegistration(
            "ag_001", _RESPONSE, "sha256:abc123", "http://test",
            hashlib.sha256(b"KvKey-test").hexdigest(), datetime.now(timezone.utc),
        )
        _write_cache(path, cache)
        found = _read_cache(path)
        assert found is not None
        assert found.agent_id == "ag_001"
        assert found.payload_hash == "sha256:abc123"
        assert found.api_url == "http://test"
        assert found.api_key_hash == hashlib.sha256(b"KvKey-test").hexdigest()
        assert found.response == _RESPONSE
        assert found.registered_at.tzinfo is not None

    def test_read_missing_returns_none(self) -> None:
        assert _read_cache(_cache_path("nonexistent")) is None

    def test_read_corrupt_json_returns_none(self) -> None:
        path = _cache_path("bot")
        path.parent.mkdir(parents=True)
        path.write_text("NOT VALID JSON!!!")
        assert _read_cache(path) is None

    def test_read_missing_keys_returns_none(self) -> None:
        path = _cache_path("bot")
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({"agent_id": "ag_001"}))
        assert _read_cache(path) is None

    def test_permission_error_on_write_logs_warning(self, caplog: pytest.LogCaptureFixture) -> None:
        cache = _CachedRegistration(
            "ag_001", _RESPONSE, "sha256:abc", "http://test", "digest",
            datetime.now(timezone.utc),
        )
        with patch("kyvvu_engine.io.platform.os.replace", side_effect=OSError("disk full")):
            _write_cache(_cache_path("bot"), cache)
        assert "Could not write registration cache" in caplog.text


class TestIsCacheFresh:
    def test_matching_profile_and_url(self) -> None:
        _register()
        with patch.object(PlatformClient, "_post_once") as post:
            result = _client().register_agent(AgentProfile(name="Bot"))
        post.assert_not_called()
        assert result.source == "cache"

    def test_different_profile(self) -> None:
        _register()
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client().register_agent(AgentProfile(name="Changed Bot"))
        post.assert_called_once()
        assert result.source == "platform"

    def test_different_api_url(self) -> None:
        _register()
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client(api_url="http://other").register_agent(AgentProfile(name="Bot"))
        post.assert_called_once()
        assert result.source == "platform"

    def test_rotated_key_refreshes_registration(self) -> None:
        _register()
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client(api_key="KvKey-other").register_agent(AgentProfile(name="Bot"))
        post.assert_called_once()
        assert result.source == "platform"

    def test_cache_without_key_hash_is_not_reused(self) -> None:
        _register()
        path = _cache_path("bot")
        cache = json.loads(path.read_text())
        del cache["api_key_hash"]
        path.write_text(json.dumps(cache))
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client().register_agent(AgentProfile(name="Bot"))
        post.assert_called_once()
        assert result.source == "platform"

    def test_no_ttl_never_expires(self) -> None:
        _register()
        _rewrite_timestamp(datetime(2020, 1, 1, tzinfo=timezone.utc))
        with patch.object(PlatformClient, "_post_once") as post:
            result = _client().register_agent(AgentProfile(name="Bot"))
        post.assert_not_called()
        assert result.source == "cache"

    def test_ttl_not_expired(self) -> None:
        _register()
        _rewrite_timestamp(datetime.now(timezone.utc) - timedelta(minutes=5))
        with patch.object(PlatformClient, "_post_once") as post:
            result = _client(ttl=3600).register_agent(AgentProfile(name="Bot"))
        post.assert_not_called()
        assert result.source == "cache"

    def test_ttl_expired(self) -> None:
        _register()
        _rewrite_timestamp(datetime.now(timezone.utc) - timedelta(hours=2))
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client(ttl=3600).register_agent(AgentProfile(name="Bot"))
        post.assert_called_once()
        assert result.source == "platform"

    def test_missing_registered_at_with_ttl(self) -> None:
        _register()
        path = _cache_path("bot")
        cache = json.loads(path.read_text())
        del cache["registered_at"]
        path.write_text(json.dumps(cache))
        with patch.object(PlatformClient, "_post_once", return_value=_RESPONSE) as post:
            result = _client(ttl=3600).register_agent(AgentProfile(name="Bot"))
        post.assert_called_once()
        assert result.source == "platform"
