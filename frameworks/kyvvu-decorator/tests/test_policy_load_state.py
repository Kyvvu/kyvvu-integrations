# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""decorator integration surface for policy load state and non-enforcement.

An decorator integration user running ``python agent.py`` has no logging handler configured and
would never see a ``logger.warning``. These tests pin the two ways they can
find out that their agent is enforcing nothing: reading
:meth:`Kyvvu.policy_status` deliberately, and being told on stderr whether they
asked or not.
"""
from __future__ import annotations

import json
import urllib.error
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu, PolicyLoadError, PolicyLoadState, PolicySourceKind, PolicyStatus
from kyvvu_engine.io import runner as runner_mod


@pytest.fixture(autouse=True)
def _fresh_signals() -> Any:
    """The once-per-process signal ledger must not leak between tests."""
    runner_mod._reset_policy_signals()
    yield
    runner_mod._reset_policy_signals()


def _client(**overrides: Any) -> Kyvvu:
    defaults: dict[str, Any] = dict(
        api_url="http://localhost:8000",
        api_key="KvKey-test",
        agent_key="test-agent",
        agent_id="agent-1",
        log_location="none",
    )
    defaults.update(overrides)
    return Kyvvu(**defaults)


def _good_policy() -> dict[str, Any]:
    return {
        "id": 1,
        "name": "ok-policy",
        "enforcement_point": "step_execution",
        "rule_type": "field_not_empty",
        "params": {"field": "step_name"},
        "severity": "low",
        "enabled": True,
    }


def _bad_policy() -> dict[str, Any]:
    return {
        "id": 2,
        "name": "bad-rule",
        "enforcement_point": "step_execution",
        "rule_type": "no_such_rule_function",
        "params": {},
        "severity": "high",
        "enabled": True,
    }


def _http_response(policies: list[dict[str, Any]]) -> MagicMock:
    mock = MagicMock()
    mock.read.return_value = json.dumps(policies).encode()
    mock.headers = {}
    mock.__enter__ = lambda s: s
    mock.__exit__ = MagicMock(return_value=False)
    return mock


class TestPolicyStatusOnTheClient:
    def test_policy_status_is_readable(self) -> None:
        kv = _client()
        with patch("urllib.request.urlopen", return_value=_http_response([_good_policy()])):
            kv.runner.fetch_policies()

        status = kv.policy_status()
        assert isinstance(status, PolicyStatus)
        assert status.load_state is PolicyLoadState.enforcing
        assert status.policy_count == 1

    def test_load_state_shorthand(self) -> None:
        kv = _client()
        with patch("urllib.request.urlopen", return_value=_http_response([])):
            kv.runner.fetch_policies()

        assert kv.policy_load_state is PolicyLoadState.none_configured

    def test_unavailable_before_anything_is_loaded(self) -> None:
        assert _client().policy_load_state is PolicyLoadState.unavailable

    def test_fetch_failure_is_distinguishable_from_an_empty_set(self) -> None:
        kv = _client()
        with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("down")):
            kv.runner.fetch_policies()

        assert kv.policy_load_state is PolicyLoadState.unavailable

    def test_a_refused_set_raises_and_names_the_policy(self) -> None:
        """No "dropped" state: the set is refused, whole, with a name."""
        kv = _client()
        with patch(
            "urllib.request.urlopen",
            return_value=_http_response([_good_policy(), _bad_policy()]),
        ):
            with pytest.raises(PolicyLoadError) as excinfo:
                kv.runner.fetch_policies()

        assert "bad-rule" in str(excinfo.value)
        assert "no_such_rule_function" in str(excinfo.value)
        assert kv.policy_load_state is PolicyLoadState.unavailable

    def test_the_client_no_longer_has_dropped_policies(self) -> None:
        assert not hasattr(_client(), "dropped_policies")


class TestSignalReachesAPlainScript:
    def test_running_a_step_announces_an_empty_policy_set(
        self, capfd: pytest.CaptureFixture[str]
    ) -> None:
        """The ``python agent.py`` path: no handler configured, still told."""
        kv = _client()

        @kv.step(kind="step.model")
        def call_model(prompt: str) -> str:
            return prompt.upper()

        with patch("urllib.request.urlopen", return_value=_http_response([])):
            task_id = kv.start_task()
            call_model("hello")
            kv.end_task(task_id)

        err = capfd.readouterr().err
        assert "UNGOVERNED" in err
        assert "state=none_configured" in err

    def test_announced_once_not_per_step(self, capfd: pytest.CaptureFixture[str]) -> None:
        kv = _client()

        @kv.step(kind="step.model")
        def call_model(prompt: str) -> str:
            return prompt

        with patch("urllib.request.urlopen", return_value=_http_response([])):
            task_id = kv.start_task()
            for _ in range(4):
                call_model("hello")
            kv.end_task(task_id)

        assert capfd.readouterr().err.count("KYVVU: 0 policies") == 1


class TestConstructionRequiresAPolicySource:
    def test_local_client_defaults_to_its_example(self) -> None:
        kv = Kyvvu(api_key="", agent_id="local", log_location="none")
        try:
            kv.end_task(kv.start_task())
            assert kv.policy_status().policy_count > 0
        finally:
            kv.runner.stop()

    def test_settings_expose_the_resolved_source(self) -> None:
        kv = _client()
        assert kv._settings.policy_source_kind() is PolicySourceKind.api
        assert kv._settings.has_policy_source() is True

    def test_env_configured_settings_are_not_reported_missing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """The documented env-var path must not be told its settings are unset.

        ``Kyvvu(api_key=..., agent_key=...)`` with ``KV_API_URL`` exported is
        the form the docs use. Passing the unsupplied arguments through as
        ``None`` overrode ``KyvvuSettings``' env-var defaults, so construction-time validation's
        construction check named all three settings as missing while all three
        were in fact set.
        """
        monkeypatch.setenv("KV_API_URL", "http://localhost:8000")
        monkeypatch.setenv("KV_API_KEY", "KvKey-from-env")
        monkeypatch.setenv("KV_AGENT_KEY", "env-agent")
        monkeypatch.setenv("KV_LOG_LOCATION", "none")

        kv = Kyvvu(agent_id="agent-1")

        assert kv._settings.api_url == "http://localhost:8000"
        assert kv._settings.api_key == "KvKey-from-env"
        assert kv._settings.agent_key == "env-agent"
        assert kv._settings.policy_source_kind() is PolicySourceKind.api
        assert kv.runner is not None  # no construction error

    def test_partially_supplied_kwargs_still_read_the_environment(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """An explicit kwarg wins; an omitted one falls back to ``KV_*``."""
        monkeypatch.setenv("KV_API_URL", "http://from-env:8000")
        monkeypatch.setenv("KV_API_KEY", "KvKey-from-env")
        monkeypatch.setenv("KV_AGENT_KEY", "env-agent")
        monkeypatch.setenv("KV_LOG_LOCATION", "none")

        kv = Kyvvu(api_key="KvKey-explicit", agent_key="explicit-agent", agent_id="a")

        assert kv._settings.api_url == "http://from-env:8000"
        assert kv._settings.api_key == "KvKey-explicit"
        assert kv._settings.agent_key == "explicit-agent"

    def test_an_explicit_empty_api_url_is_still_honoured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """``api_url=""`` is a deliberate "no API", not an omission."""
        monkeypatch.setenv("KV_API_URL", "http://from-env:8000")
        monkeypatch.delenv("KV_API_KEY", raising=False)
        monkeypatch.delenv("KV_AGENT_KEY", raising=False)
        monkeypatch.setenv("KV_POLICY_CACHE_PATH", "")

        kv = Kyvvu(api_url="", agent_id="a", log_location="none")

        assert kv._settings.api_url == ""
        assert kv._settings.policy_source_kind() is PolicySourceKind.none


class TestPublicSurface:
    def test_load_state_types_are_importable_from_the_package_root(self) -> None:
        import kyvvu

        for name in (
            "PolicyStatus",
            "PolicyLoadState",
            "PolicySourceKind",
        ):
            assert name in kyvvu.__all__
            assert hasattr(kyvvu, name)
        assert "DroppedPolicy" not in kyvvu.__all__
