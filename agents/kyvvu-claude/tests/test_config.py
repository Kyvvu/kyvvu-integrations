"""Tests for kyvvu_claude.config — load, save, defaults, permissions."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude.config import Config, ConfigLoadError, load, save


class TestConfigDefaults:
    """Config defaults and property tests."""

    def test_defaults(self) -> None:
        cfg = Config()
        assert cfg.api_url == "https://platform.kyvvu.com"
        assert cfg.log_location == ""
        assert cfg.log_format == "kv"
        assert cfg.api_key == ""
        assert cfg.agent_id is None
        assert cfg.enforce is True  # enforce on by default since WP2 (#987)
        assert cfg.environment == "production"
        assert cfg.risk_classification == "limited"
        assert cfg.session_idle_timeout_seconds == 300
        assert cfg.log_full_content is False

    def test_is_initialized_false_by_default(self) -> None:
        assert Config().is_initialized is False

    def test_is_initialized_true_when_agent_id_set(self) -> None:
        assert Config(agent_id="abc").is_initialized is True

    def test_masked_api_key_empty(self) -> None:
        assert Config().masked_api_key() == "(not set)"

    def test_masked_api_key_short(self) -> None:
        assert Config(api_key="short").masked_api_key() == "***"

    def test_masked_api_key_normal(self) -> None:
        cfg = Config(api_key="KvKey-abcdef-ghijklmnop")
        masked = cfg.masked_api_key()
        assert masked.startswith("KvKey-a")
        assert masked.endswith("mnop")
        assert "**..." in masked


class TestEffectiveLogLocation:
    """Tests for the effective_log_location property."""

    def test_empty_defaults_to_api_url(self) -> None:
        cfg = Config(api_url="http://platform.kyvvu.com", log_location="")
        assert cfg.effective_log_location == "http://platform.kyvvu.com"

    def test_stdout(self) -> None:
        cfg = Config(log_location="stdout")
        assert cfg.effective_log_location == "stdout"

    def test_none_disables(self) -> None:
        cfg = Config(log_location="none")
        assert cfg.effective_log_location is None

    def test_off_disables(self) -> None:
        cfg = Config(log_location="off")
        assert cfg.effective_log_location is None

    def test_explicit_url(self) -> None:
        cfg = Config(log_location="http://log-collector:9090")
        assert cfg.effective_log_location == "http://log-collector:9090"

    def test_file_path(self) -> None:
        cfg = Config(log_location="/var/log/kyvvu.jsonl")
        assert cfg.effective_log_location == "/var/log/kyvvu.jsonl"


class TestConfigLoadSave:
    """Roundtrip persistence tests."""

    def test_load_returns_defaults_when_file_missing(self, tmp_config_dir: Path) -> None:
        cfg = load(config_dir=tmp_config_dir)
        assert cfg.agent_id is None
        assert cfg.api_url == "https://platform.kyvvu.com"

    def test_save_and_load_roundtrip(self, tmp_config_dir: Path) -> None:
        original = Config(
            api_url="https://platform.kyvvu.com",
            log_location="http://logs:9090",
            log_format="json",
            api_key="KvKey-test-123",
            agent_id="agent-xyz",
            enforce=True,
            environment="production",
        )
        save(original, config_dir=tmp_config_dir)
        loaded = load(config_dir=tmp_config_dir)
        assert loaded.api_url == "https://platform.kyvvu.com"
        assert loaded.log_location == "http://logs:9090"
        assert loaded.log_format == "json"
        assert loaded.api_key == "KvKey-test-123"
        assert loaded.agent_id == "agent-xyz"
        assert loaded.enforce is True
        assert loaded.environment == "production"

    def test_file_permissions_are_0600(self, tmp_config_dir: Path) -> None:
        save(Config(), config_dir=tmp_config_dir)
        config_file = tmp_config_dir / "config.json"
        mode = stat.S_IMODE(os.stat(config_file).st_mode)
        assert mode == 0o600

    def test_creates_directory_if_missing(self, tmp_path: Path) -> None:
        nested = tmp_path / "deep" / "nested" / ".kyvvu-claude"
        save(Config(agent_id="test"), config_dir=nested)
        assert (nested / "config.json").exists()

    def test_load_ignores_unknown_fields(self, tmp_config_dir: Path) -> None:
        config_file = tmp_config_dir / "config.json"
        data: dict[str, Any] = {"api_url": "http://example.com", "unknown_field": "ignored"}
        config_file.write_text(json.dumps(data))
        cfg = load(config_dir=tmp_config_dir)
        assert cfg.api_url == "http://example.com"

    def test_load_rejects_corrupt_json(self, tmp_config_dir: Path) -> None:
        config_file = tmp_config_dir / "config.json"
        config_file.write_text("{not valid json")
        with pytest.raises(ConfigLoadError):
            load(config_dir=tmp_config_dir)

    def test_load_rejects_broken_config_symlink(self, tmp_config_dir: Path) -> None:
        (tmp_config_dir / "config.json").symlink_to(tmp_config_dir / "missing.json")
        with pytest.raises(ConfigLoadError):
            load(config_dir=tmp_config_dir)

    @pytest.mark.parametrize("contents", ["{}", '{"session_id": "s1"}', "[]"])
    def test_load_rejects_config_without_fields(
        self, tmp_config_dir: Path, contents: str
    ) -> None:
        (tmp_config_dir / "config.json").write_text(contents)
        with pytest.raises(ConfigLoadError):
            load(config_dir=tmp_config_dir)
