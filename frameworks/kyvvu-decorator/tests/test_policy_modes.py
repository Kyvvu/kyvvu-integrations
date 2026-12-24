"""The decorator chooses policies by whether an API key is configured."""
import logging
from importlib.resources import files

import pytest

from kyvvu import FrameworkAdapter, Kyvvu, KyvvuConfigError
from kyvvu_engine import ActionKind, KyvvuSettings, PolicySourceKind, Verb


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


EXAMPLE = str(files("kyvvu") / "manifests" / "example.yaml")
POLICY = {"name": "Mine", "rule_type": "field_not_empty", "params": {"field": "step_name"},
          "severity": "low", "enforcement_point": "step_execution"}


class _OtherAdapter(FrameworkAdapter):
    example_package = "kyvvu_other"


@pytest.fixture
def local(monkeypatch):
    """Build clients without an API key, and stop their runners."""
    for name in ("KV_API_KEY", "KV_POLICY_FILE", "KV_AGENT_KEY"):
        monkeypatch.delenv(name, raising=False)
    clients = []

    def build(**options):
        clients.append(Kyvvu(log_location="none", **options))
        return clients[-1]

    yield build
    for client in clients:
        client.runner.stop()


def _warnings(caplog):
    return [r.getMessage() for r in caplog.records if r.name == "kyvvu.core" and r.levelno == logging.WARNING]


@pytest.mark.parametrize("source", ["policy_file", "environment", "policies", "no policies"])
def test_the_users_policies_win_over_the_example(local, tmp_path, monkeypatch, caplog, source):
    path = tmp_path / "mine.yaml"
    path.write_text("name: Mine\npolicies: []\n")
    options = {"policy_file": {"policy_file": str(path)}, "environment": {},
               "policies": {"policies": [POLICY]}, "no policies": {"policies": []}}[source]
    if source == "environment":
        monkeypatch.setenv("KV_POLICY_FILE", str(path))
    kv = local(**options)
    _OtherAdapter(kv)
    settings = kv.runner.settings
    if "policies" in options:
        assert settings.policies == options["policies"] and not settings.policy_file
    else:
        assert settings.policy_file == str(path)
    assert _warnings(caplog) == []


def test_an_adapter_without_an_example_uses_the_one_of_the_decorator(local, caplog):
    kv = local()
    FrameworkAdapter(kv)
    kv.end_task(kv.start_task())
    kv.end_task(kv.start_task())
    assert kv.runner.settings.policy_file == EXAMPLE
    [warning] = _warnings(caplog)
    assert "the example of kyvvu is used" in warning


@pytest.mark.parametrize("loaded", [False, True], ids=["second integration", "policies already loaded"])
def test_the_first_example_stays(local, caplog, loaded):
    kv = local()
    if loaded:
        kv.end_task(kv.start_task())
    else:
        FrameworkAdapter(kv)
    caplog.clear()
    _OtherAdapter(kv)
    [warning] = _warnings(caplog)
    assert "the example of kyvvu," in warning and "the example of kyvvu_other is not used" in warning
    assert kv.runner.settings.policy_file == EXAMPLE


def test_an_adapter_never_chooses_an_example_with_an_api_key(tmp_path, caplog):
    kv = _platform_client(tmp_path)
    FrameworkAdapter(kv)
    _OtherAdapter(kv)
    try:
        assert not kv.runner.settings.policy_file
        assert _warnings(caplog) == []
    finally:
        kv.runner.stop()


@pytest.mark.parametrize(
    ("agent_key", "agent_id"), [("my-agent", "my-agent"), ("jan de vries/bot", "jan-de-vries-bot")],
)
def test_a_local_agent_runs_under_its_key(local, agent_key, agent_id):
    kv = local(agent_key=agent_key, declared_tools=["read"])
    steps = []

    class Sink:
        runs_inline = True

        def export_task(self, exported_id, task_id, exported):
            steps.extend((exported_id, step["step_name"]) for step in exported)
            return True

    kv.runner._exporters.append(Sink())

    @kv.step(ActionKind.step_resource, Verb.GET)
    def read():
        return "done"

    task = kv.start_task()
    assert read() == "done"
    kv.end_task(task)
    kv.flush()
    assert (agent_id, "read") in steps


def test_a_local_agent_without_a_key_gets_one(local):
    kv = local(framework="langchain")
    assert kv.agent_id.startswith("langchain-")
    kv.end_task(kv.start_task())


def test_registration_without_an_api_key_still_asks_for_one(local):
    with pytest.raises(KyvvuConfigError, match="api_key is required"):
        local().register_agent(name="Agent")


def test_a_platform_agent_still_needs_an_id():
    kv = Kyvvu(api_key="test", agent_key="agent", log_location="none")
    assert kv.agent_id is None
    with pytest.raises(KyvvuConfigError, match="no agent_id"):
        kv.start_task()
