"""The decorator integration uses engine settings to decide whether a registration cache is fresh."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings, PlatformClient


@pytest.mark.parametrize(
    ("ttl", "environment_ttl", "expected_calls", "expected_agent_id"),
    [(0, "", 2, "ag_new"), (None, "0", 1, "ag_cached")],
    ids=["explicit-expiry", "explicit-no-expiry"],
)
def test_registration_cache_expiry_follows_engine_settings(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    ttl: int | None, environment_ttl: str, expected_calls: int, expected_agent_id: str,
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("KV_REGISTRATION_TTL", "")

    responses = [
        {"agent_id": "ag_cached", "agent_key": "my-bot"},
        {"agent_id": "ag_new", "agent_key": "my-bot"},
    ]
    with patch.object(PlatformClient, "_post_once", side_effect=responses) as post:
        first = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
        first._runner = MagicMock()
        assert first.register_agent(name="Bot")["agent_id"] == "ag_cached"

        monkeypatch.setenv("KV_REGISTRATION_TTL", environment_ttl)
        settings = KyvvuSettings(
            api_url="http://test", api_key="KvKey-test", agent_key="my-bot", registration_ttl=ttl,
        )
        second = Kyvvu(settings=settings)
        second._runner = MagicMock()
        assert second.register_agent(name="Bot")["agent_id"] == expected_agent_id
        assert post.call_count == expected_calls
