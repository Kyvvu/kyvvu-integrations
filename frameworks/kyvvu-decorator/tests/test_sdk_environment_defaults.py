# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Keep SDK-only environment names and defaults aligned with the guide."""

from __future__ import annotations

import re
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from kyvvu import Kyvvu
from kyvvu_engine import PlatformClient
from tests.template_helpers import covering_yaml


ROOT = Path(__file__).resolve().parents[3]


def _documented_sdk_defaults() -> dict[str, str]:
    guide = (ROOT / "frameworks/kyvvu-decorator/docs/configuration.md").read_text(encoding="utf-8")
    sdk_section = guide.split("## Decorator configuration", 1)[1].split("## Further reading", 1)[0]
    return dict(re.findall(r"^\| `(KV_[A-Z_]+)` \| ([^|]+) \|", sdk_section, re.MULTILINE))


def _clear_sdk_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("KV_REGISTRATION_TTL", "KV_TEMPLATE_LOCATION"):
        monkeypatch.delenv(name, raising=False)


def test_registration_cache_never_expires_until_its_documented_variable_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    assert _documented_sdk_defaults()["KV_REGISTRATION_TTL"].strip() == "unset (infinite)"
    _clear_sdk_environment(monkeypatch)
    monkeypatch.setenv("HOME", str(tmp_path))
    with patch.object(PlatformClient, "_post_once", return_value={
        "agent_id": "ag_cached", "agent_key": "example-agent",
    }) as post:
        client = Kyvvu(api_url="https://example.test", api_key="KvKey-test", agent_key="example-agent")
        client._runner = MagicMock()
        client.register_agent(name="Bot")
        assert client._settings.registration_ttl is None
        assert post.call_count == 1

        client = Kyvvu(api_url="https://example.test", api_key="KvKey-test", agent_key="example-agent")
        client._runner = MagicMock()
        client.register_agent(name="Bot")
        assert post.call_count == 1

        monkeypatch.setenv("KV_REGISTRATION_TTL", "30m")
        client = Kyvvu(api_url="https://example.test", api_key="KvKey-test", agent_key="example-agent")
        client._runner = MagicMock()
        client.register_agent(name="Bot")
        assert client._settings.registration_ttl == 1800.0
        assert post.call_count == 1


def test_builtin_template_is_used_until_its_documented_variable_is_set(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert _documented_sdk_defaults()["KV_TEMPLATE_LOCATION"].strip() == "unset"
    _clear_sdk_environment(monkeypatch)
    assert Kyvvu(api_key="KvKey-test")._template.name == "decorator"

    custom = tmp_path / "custom.yaml"
    custom.write_text(covering_yaml("custom"), encoding="utf-8")
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(custom))
    assert Kyvvu(api_key="KvKey-test")._template.name == "custom"
