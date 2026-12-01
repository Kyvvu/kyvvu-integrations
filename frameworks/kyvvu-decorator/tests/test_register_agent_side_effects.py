"""The SDK retains registration state and translates platform errors."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu
from kyvvu.exceptions import (
    KyvvuAPIError,
    KyvvuKeyRevokedError,
    KyvvuRateLimitError,
    KyvvuTimeoutError,
)
from kyvvu_engine import PlatformClient
from kyvvu_engine.io.platform import (
    KyvvuAPIError as PlatformAPIError,
    KyvvuKeyRevokedError as PlatformKeyRevokedError,
    KyvvuRateLimitError as PlatformRateLimitError,
    KyvvuTimeoutError as PlatformTimeoutError,
)
from tests.registration_adapter import registration_reply


def _make_kv() -> Kyvvu:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="my-bot")
    kv._runner = MagicMock()
    return kv


class TestSuccessfulRegistration:
    def test_agent_id_populated(self) -> None:
        kv = _make_kv()
        with registration_reply({"agent_id": "ag_001", "agent_key": "my-bot"}):
            kv.register_agent(name="Bot", purpose="Testing")
        assert kv.agent_id == "ag_001"

    def test_settings_unchanged(self) -> None:
        kv = _make_kv()
        settings_before = kv._settings
        with registration_reply({"agent_id": "ag_001"}):
            kv.register_agent(name="Bot")
        assert kv._settings is settings_before

    def test_runner_unchanged(self) -> None:
        kv = _make_kv()
        runner_before = kv._runner
        with registration_reply({"agent_id": "ag_001"}):
            kv.register_agent(name="Bot")
        assert kv._runner is runner_before

    def test_evaluate_registration_called(self) -> None:
        kv = _make_kv()
        with registration_reply({"agent_id": "ag_001"}):
            kv.register_agent(name="Bot")
        kv._runner.evaluate_registration.assert_called_once()
        agent_data, context = kv._runner.evaluate_registration.call_args.args
        assert agent_data["agent_id"] == "ag_001"
        assert context.agent_id == "ag_001"


class TestMissingAgentId:
    def test_missing_agent_id_raises_api_error(self) -> None:
        kv = _make_kv()
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformAPIError("registration response missing agent_id", 200),
        ):
            with pytest.raises(KyvvuAPIError, match="registration response missing agent_id"):
                kv.register_agent(name="Bot")


class TestHTTPErrors:
    @staticmethod
    def _rejected(kv: Kyvvu, detail: str = '{"detail":"Invalid API key"}') -> KyvvuKeyRevokedError:
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformKeyRevokedError(f"API key revoked or rejected: {detail}"),
        ):
            with pytest.raises(KyvvuKeyRevokedError) as exc_info:
                kv.register_agent(name="Bot")
        return exc_info.value

    def test_401_raises_key_revoked(self) -> None:
        kv = _make_kv()
        exc = self._rejected(kv, "revoked")
        assert exc.status_code == 401

    def test_401_names_the_default_url_and_the_unset_env_var(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("KV_API_URL", raising=False)
        kv = Kyvvu(api_key="KvKey-dev", agent_key="my-bot")
        kv._runner = MagicMock()
        exc = self._rejected(kv)
        assert exc.status_code == 401
        assert exc.response == {"detail": '{"detail":"Invalid API key"}'}
        message = str(exc)
        assert message.startswith(
            "API key rejected by https://platform.kyvvu.com "
            "(POST https://platform.kyvvu.com/api/v1/agents): "
            '{"detail":"Invalid API key"}.'
        )
        assert "another environment" in message
        assert "KV_API_URL is unset" in message

    def test_401_with_a_configured_url_names_it_without_the_unset_hint(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("KV_API_URL", "https://platform.example.com")
        kv = Kyvvu(api_key="KvKey-prod", agent_key="my-bot")
        kv._runner = MagicMock()
        message = str(self._rejected(kv))
        assert message.startswith("API key rejected by https://platform.example.com ")
        assert "KV_API_URL is unset" not in message
        assert "issued by https://platform.example.com" in message

    def test_401_with_an_explicit_url_and_no_env_var_skips_the_unset_hint(
        self, monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.delenv("KV_API_URL", raising=False)
        message = str(self._rejected(_make_kv()))
        assert message.startswith("API key rejected by http://test (POST http://test/api/v1/agents)")
        assert "KV_API_URL is unset" not in message

    @pytest.mark.parametrize("retry_after", [60, None])
    def test_429_raises_rate_limit(self, retry_after: int | None) -> None:
        kv = _make_kv()
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformRateLimitError("Rate limit exceeded: slow down", retry_after),
        ):
            with pytest.raises(KyvvuRateLimitError) as exc_info:
                kv.register_agent(name="Bot")
        assert exc_info.value.retry_after == retry_after

    def test_timeout_raises_timeout_error(self) -> None:
        kv = _make_kv()
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformTimeoutError("register_agent timed out"),
        ):
            with pytest.raises(KyvvuTimeoutError):
                kv.register_agent(name="Bot")

    def test_connection_refused_raises_api_error(self) -> None:
        kv = _make_kv()
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformAPIError("register_agent connection error: Connection refused"),
        ):
            with pytest.raises(KyvvuAPIError, match="connection error"):
                kv.register_agent(name="Bot")

    def test_500_raises_api_error(self) -> None:
        kv = _make_kv()
        with patch.object(
            PlatformClient, "register_agent",
            side_effect=PlatformAPIError("register_agent failed (HTTP 500): server error", 500),
        ):
            with pytest.raises(KyvvuAPIError) as exc_info:
                kv.register_agent(name="Bot")
        assert exc_info.value.status_code == 500
