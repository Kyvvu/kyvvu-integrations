"""``kyvvu-claude init`` options and the registration owner (#799).

``init`` could not name an owner, override the agent key or choose the
environment, so the EU AI Act "designated owner" policy warned on every
install; and a piped API key went through ``getpass``, which warned that it
could not turn echo off.
"""

from __future__ import annotations

import os
import subprocess
import sys
import warnings
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from tests._platform_server import PlatformServer
from tests.plain_runner import PlainCliRunner

from kyvvu_claude import config as config_mod
from kyvvu_claude.agent import register_agent
from kyvvu_claude.cli import app
from kyvvu_claude.config import Config

runner = PlainCliRunner()

FAKE_KEY = "KvKey-do-not-print-0123456789abcdef"  # noqa: S105 - a test value

_OWNER_POLICY = [
    {
        "id": 10,
        "name": "Agent must have a designated owner",
        "enforcement_point": "agent_registration",
        "rule_type": "field_not_empty",
        "params": {"field": "owner_id"},
        "severity": "medium",
        "enabled": True,
    }
]


@pytest.fixture()
def init_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[dict[str, Any]]:
    """Run ``init`` against a local platform and capture its registration config."""
    seen: dict[str, Any] = {}
    platform = PlatformServer()
    platform.policy_replies = [(200, _OWNER_POLICY, {"X-Kyvvu-Agent-Id": "agent_3f9c2a7b1d4e6f80"})]
    seen["url"] = platform.url
    seen["platform"] = platform
    config_dir = tmp_path / ".kyvvu-claude"
    monkeypatch.setenv("HOME", str(tmp_path))

    def fake_register(cfg: Config) -> str:
        seen["config"] = cfg
        return "agent_3f9c2a7b1d4e6f80"

    with (
        patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", config_dir),
        patch("kyvvu_claude.cli.register_agent", side_effect=fake_register),
    ):
        try:
            yield seen
        finally:
            platform.close()


class TestApiKeyIsNeverShown:
    def test_a_piped_key_is_read_without_echo_or_getpass_warning(
        self, init_env: dict[str, Any]
    ) -> None:
        with warnings.catch_warnings():
            warnings.simplefilter("error")  # a GetPassWarning fails the test
            # WP2 setup (#987) asks only for the key; the URL comes from the flag.
            result = runner.invoke(
                app, ["setup", "--api-url", str(init_env["url"])], input=f"{FAKE_KEY}\n"
            )

        assert result.exit_code == 0, result.output
        assert FAKE_KEY not in result.output
        assert "GetPassWarning" not in result.output
        assert init_env["config"].api_key == FAKE_KEY

    def test_a_real_pipe_raises_no_getpass_warning(self, tmp_path: Path) -> None:
        """Only a real process has a real pipe; CliRunner never reaches getpass.

        The URL comes from KV_API_URL and is unreachable, so setup stops right
        after reading the key and never contacts the real platform.
        """
        env = {**os.environ, "HOME": str(tmp_path), "KV_API_URL": "http://127.0.0.1:9"}
        env.pop("KV_API_KEY", None)
        for proxy in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
            env.pop(proxy, None)
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1"
        # Registration retries a transient failure three times, each bounded by
        # this timeout; the default (10 s) lets an unreachable host outlast the
        # 60 s subprocess timeout below.
        env["KV_HTTP_TIMEOUT_SECONDS"] = "2"
        proc = subprocess.run(  # noqa: S603 - fixed local command, no shell
            [sys.executable, "-c", "from kyvvu_claude.cli import app; app()", "setup"],
            input=f"{FAKE_KEY}\n",
            capture_output=True, text=True, env=env, timeout=60,
        )

        assert proc.returncode == 1
        assert "Cannot reach API" in proc.stdout or "Registration failed" in proc.stdout
        assert "GetPassWarning" not in proc.stderr
        assert FAKE_KEY not in proc.stdout + proc.stderr

    def test_the_option_skips_the_prompt_and_prints_only_a_mask(
        self, init_env: dict[str, Any]
    ) -> None:
        result = runner.invoke(
            app, ["setup", "--api-key", FAKE_KEY], input=""
        )

        assert result.exit_code == 0, result.output
        assert FAKE_KEY not in result.output
        assert "KvKey-d**...cdef" in result.output
        assert init_env["config"].api_key == FAKE_KEY

    def test_the_environment_variables_are_honoured(
        self, init_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("KV_API_KEY", FAKE_KEY)
        monkeypatch.setenv("KV_API_URL", str(init_env["url"]))

        result = runner.invoke(app, ["setup"], input="")

        assert result.exit_code == 0, result.output
        assert FAKE_KEY not in result.output
        assert init_env["config"].api_key == FAKE_KEY
        assert init_env["config"].api_url == init_env["url"]

    def test_an_empty_key_is_refused(self, init_env: dict[str, Any]) -> None:
        result = runner.invoke(
            app, ["setup", "--api-url", str(init_env["url"])], input="\n"
        )

        assert result.exit_code == 5
        assert "API key is required" in result.output
        assert "config" not in init_env


class TestOwnerKeyAndEnvironment:
    def test_the_options_reach_the_registration(self, init_env: dict[str, Any]) -> None:
        result = runner.invoke(
            app,
            [
                "setup", "--api-key", FAKE_KEY, "--owner", "ada@example.com",
                "--agent-key", "claude-code-ci", "--environment", "staging",
            ],
            input="",
        )

        assert result.exit_code == 0, result.output
        cfg = init_env["config"]
        assert cfg.owner_id == "ada@example.com"
        assert cfg.agent_key == "claude-code-ci"
        assert cfg.environment == "staging"
        assert "agent key claude-code-ci" in result.output
        # The local registration check sees the owner, so it does not warn.
        assert "designated owner" not in result.output

    def test_the_defaults_are_unchanged(
        self, init_env: dict[str, Any], monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.delenv("KV_ENVIRONMENT", raising=False)

        result = runner.invoke(
            app, ["setup", "--api-key", FAKE_KEY], input=""
        )

        assert result.exit_code == 0, result.output
        cfg = init_env["config"]
        assert cfg.owner_id == ""
        assert cfg.agent_key == Config().agent_key
        assert cfg.agent_key.startswith("claude-code-")
        assert cfg.environment == "production"

    def test_an_unknown_environment_is_refused(self, init_env: dict[str, Any]) -> None:
        result = runner.invoke(
            app, ["setup", "--api-key", FAKE_KEY, "--environment", "prod"],
            input="",
        )

        assert result.exit_code != 0
        assert "config" not in init_env

    def test_no_owner_still_warns_when_the_platform_recorded_none(
        self, init_env: dict[str, Any]
    ) -> None:
        """Nothing cached from the platform: the warning is genuine."""
        result = runner.invoke(
            app,
            ["setup", "--api-url", str(init_env["url"]), "--api-key", FAKE_KEY],
        )

        assert result.exit_code == 0, result.output
        assert "WARNING: Agent must have a designated owner" in result.output


class TestRegistrationPayloadOwner:
    def test_an_owner_is_sent_as_owner_id(
        self, init_env: dict[str, Any], tmp_config_dir: Path,
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        cfg = Config(api_url=platform.url, api_key="KvKey-test", owner_id="ada@example.com")

        assert register_agent(cfg, config_dir=tmp_config_dir)
        assert platform.posts[0]["owner_id"] == "ada@example.com"

    def test_no_owner_sends_no_owner_id(
        self, init_env: dict[str, Any], tmp_config_dir: Path,
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        cfg = Config(api_url=platform.url, api_key="KvKey-test")

        assert register_agent(cfg, config_dir=tmp_config_dir)
        assert platform.posts[0].get("owner_id") is None

    def test_setting_an_owner_re_registers(
        self, init_env: dict[str, Any], tmp_config_dir: Path,
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        cfg = Config(api_url=platform.url, api_key="KvKey-test")
        assert register_agent(cfg, config_dir=tmp_config_dir)

        cfg.owner_id = "ada@example.com"
        assert register_agent(cfg, config_dir=tmp_config_dir)

        assert len(platform.posts) == 2
        assert platform.posts[0].get("owner_id") is None
        assert platform.posts[1]["owner_id"] == "ada@example.com"

    def test_the_platform_default_owner_is_remembered(
        self, init_env: dict[str, Any], tmp_config_dir: Path,
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        platform.registration_replies = [
            (201, {"agent_id": "agent_3f9c2a7b1d4e6f80", "owner_id": "keyholder@example.com"})
        ]
        cfg = Config(api_url=platform.url, api_key="KvKey-test")

        agent_id = register_agent(cfg, config_dir=tmp_config_dir)
        cfg.agent_id = agent_id
        config_mod.save(cfg, config_dir=tmp_config_dir)
        with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
            status = runner.invoke(app, ["status"])

        assert "keyholder@example.com" in status.output

    def test_a_cache_for_another_agent_is_not_trusted(
        self, init_env: dict[str, Any], tmp_config_dir: Path,
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        platform.registration_replies = [
            (201, {"agent_id": "agent_first", "owner_id": "keyholder@example.com"}),
            (201, {"agent_id": "agent_other", "owner_id": "other@example.com"}),
        ]
        cfg = Config(api_url=platform.url, api_key="KvKey-test")
        first = register_agent(cfg, config_dir=tmp_config_dir)
        other = Config(api_url=platform.url, api_key="KvKey-test", agent_key="other")
        second = register_agent(other, config_dir=tmp_config_dir)
        other.agent_id = second
        config_mod.save(other, config_dir=tmp_config_dir)
        with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
            status = runner.invoke(app, ["status"])

        assert first == "agent_first"
        assert second == "agent_other"
        assert len(platform.posts) == 2
        assert "other@example.com" in status.output
        assert "keyholder@example.com" not in status.output

    def test_the_configured_owner_wins(
        self, init_env: dict[str, Any],
    ) -> None:
        platform: PlatformServer = init_env["platform"]
        platform.registration_replies = [
            (201, {"agent_id": "agent_3f9c2a7b1d4e6f80", "owner_id": "keyholder@example.com"})
        ]
        platform.policy_replies = [(200, [{
            "id": 11,
            "name": "Owner must be Ada",
            "enforcement_point": "agent_registration",
            "rule_type": "field_in_list",
            "params": {"field": "owner_id", "values": ["ada@example.com"]},
            "severity": "medium",
            "enabled": True,
        }], {"X-Kyvvu-Agent-Id": "agent_3f9c2a7b1d4e6f80"})]

        with patch("kyvvu_claude.cli.register_agent", register_agent):
            result = runner.invoke(
                app,
                [
                    "setup", "--api-url", str(platform.url),
                    "--api-key", "KvKey-test", "--owner", "ada@example.com",
                ],
            )

        assert result.exit_code == 0, result.output
        assert platform.posts[0]["owner_id"] == "ada@example.com"
        assert "Owner must be Ada" not in result.output


class TestInitUsesThePlatformOwner:
    def test_no_warning_when_the_platform_filled_in_the_owner(
        self, init_env: dict[str, Any]
    ) -> None:
        """The false warning of #799: the platform had an owner, init said none."""
        platform: PlatformServer = init_env["platform"]
        platform.registration_replies = [
            (201, {"agent_id": "agent_3f9c2a7b1d4e6f80", "owner_id": "keyholder@example.com"})
        ]

        with patch("kyvvu_claude.cli.register_agent", register_agent):
            result = runner.invoke(
                app,
                ["setup", "--api-url", str(platform.url), "--api-key", FAKE_KEY],
            )

        assert result.exit_code == 0, result.output
        assert "designated owner" not in result.output
        assert len(platform.posts) == 1


def test_a_saved_config_round_trips_the_owner(tmp_config_dir: Path) -> None:
    config_mod.save(Config(agent_id="a", owner_id="ada@example.com"), config_dir=tmp_config_dir)
    assert config_mod.load(tmp_config_dir).owner_id == "ada@example.com"
