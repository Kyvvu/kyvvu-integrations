"""Agent registration preserves its identity across repeat setup."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from tests._platform_server import PlatformServer

from kyvvu_claude.agent import RegistrationError, register_agent
from kyvvu_claude.config import Config


@pytest.fixture()
def platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[PlatformServer]:
    monkeypatch.setenv("HOME", str(tmp_path))
    server = PlatformServer()
    try:
        yield server
    finally:
        server.close()


class TestRegistration:
    """Register through the same platform endpoint that setup uses."""

    def test_successful_registration(
        self, platform: PlatformServer, tmp_config_dir: Path,
    ) -> None:
        config = Config(api_url=platform.url, api_key="KvKey-test")

        agent_id = register_agent(config, config_dir=tmp_config_dir)

        assert agent_id == "agent_3f9c2a7b1d4e6f80"
        assert len(platform.posts) == 1
        assert platform.post_authorizations == ["Bearer KvKey-test"]

    def test_401_raises_clear_error(
        self, platform: PlatformServer, tmp_config_dir: Path,
    ) -> None:
        platform.registration_replies = [(401, {"detail": "invalid API key"})]
        config = Config(api_url=platform.url, api_key="KvKey-bad")

        with pytest.raises(RegistrationError, match="invalid|revoked|rejected"):
            register_agent(config, config_dir=tmp_config_dir)

    def test_network_error_raises(self, tmp_config_dir: Path) -> None:
        config = Config(api_url="http://127.0.0.1:9", api_key="KvKey-test")

        with pytest.raises(RegistrationError, match="Network|connection|refused"):
            register_agent(config, config_dir=tmp_config_dir)

    def test_cache_hit_skips_api_call(
        self, platform: PlatformServer, tmp_config_dir: Path,
    ) -> None:
        config = Config(api_url=platform.url, api_key="KvKey-test")
        first = register_agent(config, config_dir=tmp_config_dir)
        platform.registration_replies = [(201, {"agent_id": "agent_changed"})]

        second = register_agent(config, config_dir=tmp_config_dir)

        assert second == first
        assert len(platform.posts) == 1

    def test_cache_miss_different_url_re_registers(
        self, platform: PlatformServer, tmp_config_dir: Path,
    ) -> None:
        config = Config(api_url=platform.url, api_key="KvKey-test")
        first = register_agent(config, config_dir=tmp_config_dir)
        other = PlatformServer()
        try:
            other.registration_replies = [(201, {"agent_id": "agent_new_platform"})]
            config.api_url = other.url
            second = register_agent(config, config_dir=tmp_config_dir)
        finally:
            other.close()

        assert first == "agent_3f9c2a7b1d4e6f80"
        assert second == "agent_new_platform"
        assert len(other.posts) == 1

    def test_cache_miss_payload_changed_re_registers(
        self, platform: PlatformServer, tmp_config_dir: Path,
    ) -> None:
        platform.registration_replies = [
            (201, {"agent_id": "agent_first"}),
            (201, {"agent_id": "agent_new_profile"}),
        ]
        config = Config(api_url=platform.url, api_key="KvKey-test")
        first = register_agent(config, config_dir=tmp_config_dir)
        config.owner_id = "owner@kyvvu.com"

        second = register_agent(config, config_dir=tmp_config_dir)

        assert first == "agent_first"
        assert second == "agent_new_profile"
        assert len(platform.posts) == 2
        assert platform.posts[1]["owner_id"] == "owner@kyvvu.com"
