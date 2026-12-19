# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Tests for the ``kyvvu acs serve`` CLI and the ``build_guardian`` builder.

The app is exercised IN-PROCESS via ``fastapi.testclient.TestClient`` — never a
bound uvicorn socket — so these are ASGI-level tests of exactly the app
``serve`` would hand to uvicorn.
"""

from __future__ import annotations

import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest
import typer
import yaml
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from kyvvu_acs.cli import app, build_guardian, guardian_methods_evaluated
from kyvvu_acs.settings import Settings

_ACS_GUARDIAN_MANIFEST = Path(__file__).resolve().parents[1] / "kyvvu_acs" / "manifests" / "acs-guardian.yaml"

runner = CliRunner()


_SESSION = "5c3d9a71-8e2b-4f60-a1d4-7b9e0c2f3a85"


def _envelope(method: str, payload: dict[str, Any], *, session_id: str = _SESSION) -> dict[str, Any]:
    return {
        "jsonrpc": "2.0", "method": method, "id": str(uuid.uuid4()),
        "params": {
            "acs_version": "0.1.0", "request_id": str(uuid.uuid4()),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": {"agent_id": "agent-1", "session_id": session_id},
            "payload": payload,
        },
    }


def _handshake(methods: list[str]) -> dict[str, Any]:
    return _envelope("handshake/hello", {
        "acs_versions_supported": ["0.1.0"],
        "methods_implemented": methods,
        "transports_supported": ["http"],
        "provenance_producer": "none",
    })


def _tool_request(command: str) -> dict[str, Any]:
    return _envelope("steps/toolCallRequest", {
        "tool": {"name": "Bash"},
        "arguments": {"command": {"value": command}},
        "raw_command": command,
        "capability": "process.execute",
    })


def _post(client: TestClient, env: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/acs", json=env)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def test_serve_help_lists_the_flags() -> None:
    """`kyvvu acs serve --help` names every flag the plan requires, including --ask."""
    # A wide width keeps rich from wrapping/truncating an option name.
    result = runner.invoke(app, ["serve", "--help"], env={"COLUMNS": "200"})
    assert result.exit_code == 0
    # Strip ANSI: with colour on (FORCE_COLOR in CI) rich highlights each flag,
    # splitting e.g. "--policy-file" into escape-separated segments; the literal
    # substring is only present once the SGR codes are removed.
    clean = re.sub(r"\x1b\[[0-9;]*m", "", result.output)
    for flag in (
        "--policy-file", "--api-url", "--api-key", "--agent-key",
        "--host", "--port", "--template", "--on-decision-failure", "--allow-unsigned", "--ask",
    ):
        assert flag in clean, f"missing flag in --help: {flag}"


def test_methods_evaluated_is_derived_not_hardcoded() -> None:
    """The evaluated set is decision-eligible ∩ mapped steps, plus the MCP namespace."""
    from kyvvu_acs.acs.hooks import MCP_NAMESPACE, STEP_METHODS, is_decision_eligible
    from kyvvu_acs.mapping import IGNORED_METHODS

    evaluated = guardian_methods_evaluated()
    assert MCP_NAMESPACE in evaluated
    for method in evaluated - {MCP_NAMESPACE}:
        assert method in STEP_METHODS
        assert is_decision_eligible(method)
        assert method[len("steps/"):] not in IGNORED_METHODS
    assert "steps/toolCallRequest" in evaluated
    assert "steps/preCompact" not in evaluated  # decision-eligible but ignored


def test_build_guardian_baseline_health_and_handshake(tmp_path: Path) -> None:
    """A baseline Guardian serves /health 200 and the handshake intersection."""
    client = TestClient(build_guardian(Settings(allow_unsigned=True, log_root=tmp_path)))
    assert client.get("/health").json()["status"] == "healthy"
    hello = _post(client, _handshake(["steps/toolCallRequest", "steps/turnEnd"]))
    assert set(hello["result"]["methods_evaluated"]) == {"steps/toolCallRequest"}


def test_build_guardian_policy_file_denies_rm_rf_root(tmp_path: Path) -> None:
    """The example manifest denies `rm -rf /` end to end, and allows a user message."""
    client = TestClient(build_guardian(
        Settings(policy_file=str(_ACS_GUARDIAN_MANIFEST), allow_unsigned=True, log_root=tmp_path)
    ))
    denied = _post(client, _tool_request("rm -rf /"))["result"]
    assert denied["decision"] == "deny"
    assert "kyvvu_block" in denied["reason_codes"]
    fired = {ref["policy_name"] for ref in denied.get("policy_references", [])}
    assert any("delete" in name.lower() or "rm" in name.lower() for name in fired), fired

    allowed = _post(client, _envelope("steps/userMessage", {"content": [{"type": "text", "value": "hi"}]}))["result"]
    assert allowed["decision"] == "allow"


def test_on_decision_failure_defaults_to_deny(tmp_path: Path) -> None:
    """The default posture is fail-closed (deny)."""
    client = TestClient(build_guardian(Settings(allow_unsigned=True, log_root=tmp_path)))
    hello = _post(client, _handshake(["steps/toolCallRequest"]))
    assert hello["result"]["on_decision_failure"] == "deny"


def test_on_decision_failure_proceed_reaches_the_app(tmp_path: Path) -> None:
    """Passing proceed flips the posture the handshake advertises."""
    client = TestClient(build_guardian(
        Settings(on_decision_failure="proceed", allow_unsigned=True, log_root=tmp_path)
    ))
    hello = _post(client, _handshake(["steps/toolCallRequest"]))
    assert hello["result"]["on_decision_failure"] == "proceed"


def test_ask_advertises_human_approver(tmp_path: Path) -> None:
    """With --ask (approver_capable) the handshake advertises a human approver."""
    client = TestClient(build_guardian(
        Settings(approver_capable=True, allow_unsigned=True, log_root=tmp_path)
    ))
    hello = _post(client, _handshake(["steps/toolCallRequest"]))
    assert hello["result"]["approver_types_supported"] == ["human"]


def test_template_overlay_reclassifies_unknown(tmp_path: Path) -> None:
    """A --template overlay turns a step.unknown tool call into step.resource GET."""
    from kyvvu_acs.acs.decider import Hook
    from kyvvu_acs.cli import _build_template_overlay
    from kyvvu_acs.mapping import to_behavior

    overlay = {"rules": [{
        "id": "overlay_probe",
        "match": {"name_pattern": "^CustomProbe$"},
        "behavior": {"kind": "step.resource", "verb": "GET", "step_name": "CustomProbe",
                     "properties": {"target": {"resource_type": "probe"}}},
    }]}
    overlay_path = tmp_path / "overlay.yaml"
    overlay_path.write_text(yaml.safe_dump(overlay), encoding="utf-8")

    def h() -> Hook:
        return Hook(method="steps/toolCallRequest", session_id="s", agent_id="a",
                    request_id="r", timestamp="2026-01-01T00:00:00Z",
                    payload={"tool": {"name": "CustomProbe"}, "arguments": {}})

    assert to_behavior(h(), task_id="t", seq=1).kind.value == "step.unknown"
    merged = _build_template_overlay(overlay_path)
    overlaid = to_behavior(h(), merged, task_id="t", seq=1)
    assert overlaid.kind.value == "step.resource"
    # Building a Guardian with the overlay does not mutate the bundled template.
    build_guardian(Settings(template_path=overlay_path, log_root=tmp_path))
    assert to_behavior(h(), task_id="t", seq=1).kind.value == "step.unknown"


def test_hmac_secrets_parsed_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings.from_env parses KV_ACS_HMAC_SECRETS into key_id -> bytes."""
    monkeypatch.setenv("KV_ACS_HMAC_SECRETS", "k1=00ff,k2=aabb")
    settings = Settings.from_env()
    assert settings.hmac_secrets == {"k1": bytes.fromhex("00ff"), "k2": bytes.fromhex("aabb")}


def test_malformed_hmac_secret_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    """A malformed KV_ACS_HMAC_SECRETS entry raises rather than being skipped."""
    monkeypatch.setenv("KV_ACS_HMAC_SECRETS", "k1=notvalidhex")
    with pytest.raises(ValueError):
        Settings.from_env()


def test_build_guardian_without_credentials_uses_own_example(tmp_path: Path) -> None:
    client = TestClient(build_guardian(Settings(allow_unsigned=True, log_root=tmp_path)))
    with client:
        assert client.get("/health").status_code == 200


def _fake_platform(captured: dict[str, Any]) -> tuple[Any, Any, Any, Any]:
    """Build stand-ins for the kyvvu_engine registration surface.

    Returns ``(FakeRunner, FakePlatformClient, FakeAgentProfile, FakeSettings)``;
    the runner records its kwargs into *captured* and the client records the
    profile it was asked to register. No network ever happens.
    """

    class _FakeRunner:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs.get("settings", kwargs))
            assert kwargs.get("settings") is captured["client_settings"]

        def ensure_policies(self) -> bool:
            return True

        def policy_status(self) -> Any:
            from types import SimpleNamespace
            from kyvvu_engine import PolicyLoadState
            return SimpleNamespace(load_state=PolicyLoadState.none_configured)

    class _FakePlatformClient:
        class APIError(Exception):
            pass

        def __init__(self, settings: Any) -> None:
            captured["client_settings"] = settings

        def register_agent(self, profile: Any, risk_classification: str = "") -> Any:
            captured["registered_profile"] = profile
            captured["risk_classification"] = risk_classification

            class _Registration:
                agent_id = "platform-agent-id-xyz"

            return _Registration()

    def _FakeAgentProfile(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    def _FakeSettings(**kwargs: Any) -> dict[str, Any]:
        return kwargs

    return _FakeRunner, _FakePlatformClient, _FakeAgentProfile, _FakeSettings


def test_api_key_alone_builds_the_platform_source() -> None:
    """An API key with no agent key is now VALID: the agent key auto-derives.

    The runner is built in ``auto`` log mode, the api_url defaults to the
    platform, and the derived agent_key is non-empty — no --agent-key needed.
    """
    from unittest.mock import patch

    from kyvvu_acs.cli import _build_runner

    captured: dict[str, Any] = {}
    runner_cls, client_cls, profile_cls, settings_cls = _fake_platform(captured)

    with patch("kyvvu_engine.KyvvuRunner", runner_cls), \
         patch("kyvvu_engine.PlatformClient", client_cls), \
         patch("kyvvu_engine.AgentProfile", profile_cls), \
         patch("kyvvu_engine.KyvvuSettings", settings_cls):
        _build_runner(Settings(api_key="KvKey-x"))  # no agent_key, no api_url

    assert captured["log_location"] == "auto"
    assert captured["api_url"] == "https://platform.kyvvu.com"
    assert captured["api_key"] == "KvKey-x"
    assert captured["agent_key"]  # non-empty, derived
    # Registration was attempted with the kyvvu-acs integration metadata.
    assert captured["registered_profile"]["metadata"]["integration"] == "kyvvu-acs"


def test_platform_source_ships_trace_to_platform() -> None:
    """Platform credentials make the runner log to the platform, not stay local."""
    from unittest.mock import patch

    from kyvvu_acs.cli import _build_runner

    captured: dict[str, Any] = {}
    runner_cls, client_cls, profile_cls, settings_cls = _fake_platform(captured)

    with patch("kyvvu_engine.KyvvuRunner", runner_cls), \
         patch("kyvvu_engine.PlatformClient", client_cls), \
         patch("kyvvu_engine.AgentProfile", profile_cls), \
         patch("kyvvu_engine.KyvvuSettings", settings_cls):
        _build_runner(
            Settings(api_key="KvKey-x", agent_key="agent-1", api_url="https://api.example")
        )
    assert captured["log_location"] == "auto"
    assert captured["api_key"] == "KvKey-x"
    assert captured["agent_key"] == "agent-1"
    assert captured["api_url"] == "https://api.example"


def test_registration_failure_exits_cleanly() -> None:
    """A rejected self-registration exits non-zero with a message, not a traceback."""
    from unittest.mock import patch

    from kyvvu_acs.cli import _build_runner

    captured: dict[str, Any] = {}
    runner_cls, client_cls, profile_cls, settings_cls = _fake_platform(captured)

    class _RejectingClient(client_cls):  # type: ignore[valid-type, misc]
        def register_agent(self, profile: Any, risk_classification: str = "") -> Any:
            raise client_cls.APIError("401 unauthorized")

    with patch("kyvvu_engine.KyvvuRunner", runner_cls), \
         patch("kyvvu_engine.PlatformClient", _RejectingClient), \
         patch("kyvvu_engine.AgentProfile", profile_cls), \
         patch("kyvvu_engine.KyvvuSettings", settings_cls):
        with pytest.raises(typer.Exit):
            _build_runner(Settings(api_key="KvKey-bad"))
    # The runner was never constructed: registration gates it.
    assert "log_location" not in captured


def test_local_source_keeps_trace_local() -> None:
    """A local (baseline) source keeps the trace local: the runner logs nowhere."""
    from unittest.mock import patch

    from kyvvu_acs.cli import _build_runner

    captured: dict[str, Any] = {}

    class _FakeRunner:
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)

    with patch("kyvvu_engine.KyvvuRunner", _FakeRunner):
        _build_runner(Settings())
    assert captured["log_location"] == "none"


def test_serve_without_credentials_starts_local_example(monkeypatch: pytest.MonkeyPatch) -> None:
    import uvicorn
    monkeypatch.setattr(uvicorn, "run", lambda *args, **kwargs: None)
    result = runner.invoke(app, ["serve", "--allow-unsigned"])
    assert result.exit_code == 0, result.output


def test_serve_without_secret_or_allow_unsigned_exits() -> None:
    """`kyvvu acs serve --baseline` with no secret and no --allow-unsigned exits."""
    result = runner.invoke(app, ["serve", ])
    assert result.exit_code != 0


def test_serve_api_key_only_needs_no_agent_key_or_url(monkeypatch: pytest.MonkeyPatch) -> None:
    """`serve --api-key KvKey-x` does not error on a missing agent key / api url.

    The whole platform surface and uvicorn are patched so NO network and NO
    socket bind happen; the test asserts the command resolves cleanly and the
    runner is built in platform (``auto``) mode with a defaulted url + key.
    """
    from unittest.mock import patch

    monkeypatch.delenv("KV_API_KEY", raising=False)
    monkeypatch.delenv("KV_AGENT_KEY", raising=False)
    monkeypatch.delenv("KV_API_URL", raising=False)

    captured: dict[str, Any] = {}
    runner_cls, client_cls, profile_cls, settings_cls = _fake_platform(captured)

    with patch("kyvvu_engine.KyvvuRunner", runner_cls), \
         patch("kyvvu_engine.PlatformClient", client_cls), \
         patch("kyvvu_engine.AgentProfile", profile_cls), \
         patch("kyvvu_engine.KyvvuSettings", settings_cls), \
         patch("uvicorn.run") as run:
        result = runner.invoke(app, ["serve", "--api-key", "KvKey-x", "--allow-unsigned"])

    assert result.exit_code == 0, result.output
    run.assert_called_once()
    assert captured["log_location"] == "auto"
    assert captured["api_url"] == "https://platform.kyvvu.com"
    assert captured["agent_key"]  # derived, non-empty
