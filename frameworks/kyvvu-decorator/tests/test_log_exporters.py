"""Tests for log_location and log_format kwargs on Kyvvu.__init__."""

from __future__ import annotations

import pytest

from kyvvu.core import Kyvvu
from kyvvu_engine.io.settings import AUTO_LOG_LOCATION


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve from constructor arguments, never from the developer's shell."""
    for var in (
        "KV_LOG_LOCATION",
        "KV_LOG_FORMAT",
        "KV_API_URL",
        "KV_API_KEY",
        "KV_AGENT_KEY",
        "KV_POLICY_FILE",
        "KV_POLICY_CACHE_PATH",
    ):
        monkeypatch.delenv(var, raising=False)


class TestLogLocationKwarg:
    def test_log_location_kwarg_passed_to_settings(self) -> None:
        """Verify Kyvvu(log_location='stdout') passes through to settings."""
        kv = Kyvvu(log_location="stdout")
        assert kv._settings.log_location == "stdout"

    def test_log_format_kwarg_passed_to_settings(self) -> None:
        """Verify Kyvvu(log_format='otlp') passes through to settings."""
        kv = Kyvvu(log_format="otlp")
        assert kv._settings.log_format == "otlp"

    def test_log_location_and_format_together(self) -> None:
        """Verify both log_location and log_format pass through."""
        kv = Kyvvu(log_location="https://platform.kyvvu.com", log_format="kv")
        assert kv._settings.log_location == "https://platform.kyvvu.com"
        assert kv._settings.log_format == "kv"

    def test_the_obviously_configured_client_sends_its_trace_to_the_platform(
        self,
    ) -> None:
        """The automatic trace destination selection repro, as an assertion about where the steps go.

        ``Kyvvu(api_url=..., api_key=..., agent_key=...)`` used to register the
        agent over HTTP and then print every step, so a user who completed
        onboarding correctly saw their agent in the dashboard and an empty
        Logs page. The old test here asserted only ``is None or isinstance(
        str)``, which no value could fail.
        """
        kv = Kyvvu(
            api_url="https://platform.kyvvu.com",
            api_key="KvKey-test",
            agent_key="my-agent",
        )

        assert kv._settings.log_location == AUTO_LOG_LOCATION
        assert kv._settings.effective_log_location == "https://platform.kyvvu.com"

    def test_an_unconfigured_client_still_falls_back_to_stdout(self) -> None:
        """No policy source -> nowhere to send it -> the terminal."""
        kv = Kyvvu()

        assert kv._settings.effective_log_location == "stdout"

    def test_log_format_default_is_kv(self) -> None:
        """Verify Kyvvu() without log_format leaves it as 'kv' (default)."""
        kv = Kyvvu()
        assert kv._settings.log_format == "kv"
