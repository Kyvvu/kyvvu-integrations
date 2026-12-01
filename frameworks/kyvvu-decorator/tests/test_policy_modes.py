"""The decorator chooses policies by whether an API key is configured (#991)."""
import pytest

from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings, PolicySourceKind


def test_local_default_enforces_example_manifest():
    kv = Kyvvu(agent_id="local", settings=KyvvuSettings(api_key="", log_location="none"))
    try:
        kv.end_task(kv.start_task())
        assert kv.policy_status().policy_count > 0
        assert kv.runner.settings.policy_source_kind() is PolicySourceKind.local
    finally:
        kv.runner.stop()


def test_platform_settings_never_carry_example_fallback():
    kv = Kyvvu(settings=KyvvuSettings(
        api_url="https://platform.invalid", api_key="test", agent_key="test", log_location="none"
    ))
    try:
        assert kv.runner.settings.policies is None
        assert not kv.runner.settings.policy_file
    finally:
        kv.runner.stop()


def test_local_explicit_file_replaces_example(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text('name: User policies\npolicies: []\n')
    kv = Kyvvu(agent_id="local", api_key="", policy_file=str(path), log_location="none")
    try:
        kv.end_task(kv.start_task())
        assert kv.policy_status().load_state.value == "none_configured"
    finally:
        kv.runner.stop()


def _platform_client(tmp_path):
    return Kyvvu(agent_id="agent_modes", settings=KyvvuSettings(
        api_url="https://platform.invalid", api_key="test", agent_key="test",
        policy_cache_path=str(tmp_path / "cache.json"), log_location="none", incident_location="none",
    ))


def test_platform_empty_answer_enforces_none(tmp_path, monkeypatch):
    from kyvvu_engine import PlatformClient
    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", lambda *_: ([], "agent_modes", ""))
    kv = _platform_client(tmp_path)
    try:
        kv.end_task(kv.start_task())
        assert kv.policy_status().load_state.value == "none_configured"
        assert kv.policy_status().policy_count == 0
    finally:
        kv.runner.stop()


def test_platform_unreachable_without_cache_refuses_start_and_never_reads_example(tmp_path, monkeypatch):
    import urllib.error
    from unittest.mock import patch
    import pytest
    from kyvvu import KyvvuConfigError
    from kyvvu_engine import PlatformClient

    def offline(*_):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", offline)
    kv = _platform_client(tmp_path)
    try:
        with patch("importlib.resources.files", side_effect=AssertionError("example loaded")):
            with pytest.raises(KyvvuConfigError, match="cannot start"):
                kv.start_task()
        assert kv.policy_status().policy_count == 0
    finally:
        kv.runner.stop()


@pytest.mark.parametrize("empty", [False, True])
def test_platform_success_then_outage_uses_last_good_cache(tmp_path, monkeypatch, empty):
    import urllib.error
    from kyvvu_engine import PlatformClient

    policy = {"name": "Platform only", "rule_type": "field_not_empty", "params": {"field": "step_name"},
              "severity": "low", "enforcement_point": "step_execution"}
    monkeypatch.setattr(
        PlatformClient, "_fetch_policy_pages", lambda *_: ([] if empty else [policy], "agent_modes", ""),
    )
    first = _platform_client(tmp_path)
    try:
        first.end_task(first.start_task())
        assert first.policy_status().policy_count == (0 if empty else 1)
    finally:
        first.runner.stop()

    def offline(*_):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", offline)
    second = _platform_client(tmp_path)
    try:
        second.end_task(second.start_task())
        assert second.policy_status().policy_count == (0 if empty else 1)
        assert second.policy_status().load_state.value == "stale_cache"
    finally:
        second.runner.stop()
