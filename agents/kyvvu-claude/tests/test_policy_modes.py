"""Claude uses its local example or platform policies, never both (#991)."""
from unittest.mock import patch
import urllib.error

import pytest
from kyvvu_engine import PlatformClient
from kyvvu_claude import config as config_mod, evaluation, session_handlers as hooks

pytestmark = pytest.mark.real_policy_fetch


def test_local_default_loads_own_example(tmp_path):
    cfg = config_mod.Config(agent_id="agent_modes", api_key="")
    runner = evaluation.build_runner(cfg, tmp_path)
    try:
        status = runner.ensure_policies()
        assert status.policy_count > 0
        assert status.source == "local"
    finally:
        runner.stop()


def test_local_explicit_file_replaces_example(tmp_path):
    path = tmp_path / "empty.yaml"
    path.write_text('name: User policies\npolicies: []\n')
    cfg = config_mod.Config(agent_id="agent_modes", api_key="", policy_file=str(path))
    runner = evaluation.build_runner(cfg, tmp_path)
    try:
        assert runner.ensure_policies().load_state.value == "none_configured"
    finally:
        runner.stop()


@pytest.mark.parametrize("empty", [False, True])
def test_platform_answer_is_the_only_set(tmp_path, monkeypatch, empty):
    policy = {"name": "Platform only", "rule_type": "field_not_empty", "params": {"field": "step_name"},
              "severity": "low", "enforcement_point": "step_execution"}
    policies = [] if empty else [policy]
    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", lambda *_: (policies, "agent_modes", ""))
    cfg = config_mod.Config(agent_id="agent_modes", api_key="test", policy_file="/nonexistent/example.yaml")
    with patch("kyvvu_claude.bundled_manifest_path", side_effect=AssertionError("example loaded")):
        runner = evaluation.build_runner(cfg, tmp_path)
        try:
            status = runner.ensure_policies()
            assert status.policy_count == len(policies)
            assert status.load_state.value == ("none_configured" if empty else "enforcing")
        finally:
            runner.stop()


@pytest.mark.parametrize("empty", [False, True])
def test_platform_outage_uses_last_good_cache(tmp_path, monkeypatch, empty):
    from kyvvu_engine.io.disk_cache import write_disk_cache
    from kyvvu_claude.policy_cache import cache_path
    policy = {"name": "Cached platform policy", "rule_type": "field_not_empty", "params": {"field": "step_name"},
              "severity": "low", "enforcement_point": "step_execution"}
    write_disk_cache(str(cache_path(tmp_path)), [] if empty else [policy])

    def offline(*_):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", offline)
    runner = evaluation.build_runner(config_mod.Config(agent_id="agent_modes", api_key="test"), tmp_path)
    try:
        outcome = evaluation.load_runner_policies(runner, tmp_path, agent_id="agent_modes", fetch_from_api=True)
        status = outcome.status
        assert status.policy_count == (0 if empty else 1)
        assert status.load_state.value == "stale_cache"
    finally:
        runner.stop()


def test_platform_without_cache_refuses_session_and_never_loads_example(tmp_path, monkeypatch):
    def offline(*_):
        raise urllib.error.URLError("offline")

    monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", offline)
    config_mod.save(config_mod.Config(agent_id="agent_modes", api_key="test", enforce=False), tmp_path)
    with patch("kyvvu_claude.bundled_manifest_path", side_effect=AssertionError("example loaded")):
        result = hooks.handle_session_start({"session_id": "no-cache", "source": "startup"}, tmp_path)
    assert result["continue"] is False
    assert "cannot start" in result["stopReason"]
