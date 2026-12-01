"""ACS chooses the local example only without platform credentials (#991)."""
from unittest.mock import patch
import urllib.error

import pytest
import typer
from kyvvu_engine import PlatformClient
from kyvvu_acs.cli import _build_runner, build_guardian
from kyvvu_acs.settings import Settings


def test_local_default_uses_acs_example():
    runner, _ = _build_runner(Settings())
    try:
        runner.ensure_policies()
        assert runner.policy_status().policy_count > 0
        assert runner.settings.policy_source_kind().value == "local"
    finally:
        runner.stop()


def test_local_explicit_file_replaces_example(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text('name: User policies\npolicies: []\n')
    runner, _ = _build_runner(Settings(policy_file=str(path)))
    try:
        runner.ensure_policies()
        assert runner.policy_status().load_state.value == "none_configured"
    finally:
        runner.stop()


@pytest.mark.parametrize("outcome", ["live", "empty", "unreachable", "cached", "cached_empty"])
def test_platform_modes_never_load_example(tmp_path, monkeypatch, outcome):
    from kyvvu_engine.io.disk_cache import write_disk_cache
    cache = tmp_path / "cache.json"
    monkeypatch.setenv("KV_POLICY_CACHE_PATH", str(cache))
    policy = {"name": "Platform only", "rule_type": "field_not_empty", "params": {"field": "step_name"},
              "severity": "low", "enforcement_point": "step_execution"}
    if outcome in {"cached", "cached_empty"}:
        write_disk_cache(str(cache), [] if outcome == "cached_empty" else [policy])

    def fetch(*_):
        if outcome in {"unreachable", "cached", "cached_empty"}:
            raise urllib.error.URLError("offline")
        return ([] if outcome == "empty" else [policy]), "agent_modes", ""

    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", fetch)
    with patch("kyvvu_acs.cli._self_register", return_value="agent_modes"), patch(
        "kyvvu_engine.load_manifest_policies", side_effect=AssertionError("example loaded")
    ):
        settings = Settings(api_key="test", allow_unsigned=True, log_root=tmp_path)
        if outcome == "unreachable":
            with pytest.raises(typer.Exit):
                build_guardian(settings)
        else:
            runner, _ = _build_runner(settings)
            monkeypatch.setattr("kyvvu_acs.cli._build_runner", lambda _: (runner, "agent_modes"))
            try:
                build_guardian(settings)
                status = runner.ensure_policies()
                expected = {
                    "live": "enforcing", "empty": "none_configured",
                    "cached": "stale_cache", "cached_empty": "stale_cache",
                }
                assert status.load_state.value == expected[outcome]
                assert status.policy_count == (0 if outcome in {"empty", "cached_empty"} else 1)
            finally:
                runner.stop()
