"""The policy source table shared by in-process framework clients."""
from __future__ import annotations

from importlib import import_module
from importlib.resources import files
from pathlib import Path
from typing import Any, Callable, ClassVar
from unittest.mock import patch
import urllib.error

import pytest
from kyvvu_engine import KyvvuSettings, PlatformClient
from kyvvu_engine.io.disk_cache import write_disk_cache


class FrameworkPolicyModes:
    module: ClassVar[str]

    def client(self, cache: Path, key: str = "") -> Any:
        return import_module("kyvvu").Kyvvu(agent_id="agent_modes", settings=KyvvuSettings(
            api_key=key, agent_key="modes", policy_file=str(files(self.module) / "manifests" / "example.yaml"),
            policy_cache_path=str(cache), log_location="none", incident_location="none",
        ))

    @pytest.fixture
    def attach(self) -> Callable[[Any], Any]:
        """Return what builds this integration's handler on a client."""
        raise NotImplementedError

    def test_local_enforces_own_example(
        self, attach: Callable[[Any], Any], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture,
    ) -> None:
        for name in ("KV_API_KEY", "KV_POLICY_FILE"):
            monkeypatch.delenv(name, raising=False)
        client = import_module("kyvvu").Kyvvu(log_location="none")
        attach(client)
        try:
            client.end_task(client.start_task())
            assert client.policy_status().load_state.value == "enforcing"
            assert client.runner.settings.policy_file == str(files(self.module) / "manifests" / "example.yaml")
            assert client.runner.settings.policy_source_kind().value == "local"
            [warning] = [r.getMessage() for r in caplog.records if "No manifest is set" in r.getMessage()]
            assert f"the example of {self.module} is used" in warning
        finally:
            client.runner.stop()

    @pytest.mark.parametrize("outcome", ["live", "empty", "unreachable", "cached", "cached_empty"])
    def test_platform_never_loads_example(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, outcome: str,
    ) -> None:
        cache = tmp_path / "cache.json"
        policy = {"name": "platform-only", "rule_type": "field_not_empty", "params": {"field": "step_name"},
                  "severity": "low", "enforcement_point": "step_execution"}
        if outcome in {"cached", "cached_empty"}:
            write_disk_cache(str(cache), [] if outcome == "cached_empty" else [policy])

        def fetch(*args: Any, **kwargs: Any) -> Any:
            if outcome in {"unreachable", "cached", "cached_empty"}:
                raise urllib.error.URLError("test platform unavailable")
            return ([] if outcome == "empty" else [policy]), "agent_modes", ""

        monkeypatch.setattr(PlatformClient, "_fetch_policy_pages", fetch)
        client = self.client(cache, "test-key")
        try:
            assert client.runner.settings.policies is None
            assert not client.runner.settings.policy_file
            with patch("importlib.resources.files", side_effect=AssertionError("example fallback loaded")):
                status = client.runner.ensure_policies()
                if outcome == "unreachable":
                    with pytest.raises(import_module("kyvvu").KyvvuConfigError, match="cannot start"):
                        client.start_task()
                else:
                    client.end_task(client.start_task())
            expected = {
                "live": "enforcing", "empty": "none_configured", "unreachable": "unavailable",
                "cached": "stale_cache", "cached_empty": "stale_cache",
            }
            assert status.load_state.value == expected[outcome]
            assert status.policy_count == (0 if outcome in {"empty", "cached_empty", "unreachable"} else 1)
        finally:
            client.runner.stop()
