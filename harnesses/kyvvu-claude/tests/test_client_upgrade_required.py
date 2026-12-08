# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""kyvvu-claude announces itself and maps a version refusal onto non-enforcement reporting.

The platform answers a too-old client with ``426 client_upgrade_required``.
With a cached set the session stays governed (``stale_cache``) and says it
needs an upgrade; with nothing cached it is unavailable and denies under
``enforce``, naming the upgrade as the remedy rather than the network.
"""

from __future__ import annotations

import io
import json
import urllib.error
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from kyvvu_engine.io.runner import KyvvuRunner

from tests._platform_server import PlatformServer

from kyvvu_claude import (
    __version__,
    agent,
    config as config_mod,
    evaluation,
    session_handlers as hooks,
    policy_cache,
    policy_state,
)
from kyvvu_claude.policy_cache import FetchOutcome

_REAL_FETCH_POLICIES = KyvvuRunner.fetch_policies

REFUSAL = {
    "detail": "This platform no longer serves this client.",
    "code": "client_upgrade_required",
    "min_engine_version": "9.0.0",
    "min_policy_schema": 1,
    "upgrade": "pip install -U 'kyvvu-claude' 'kyvvu-engine>=9.0.0'",
}

# Unknown installation ownership must name both supported installation methods.
UPGRADE = "uv tool upgrade kyvvu-claude"
PIP_UPGRADE = "pip install -U kyvvu-claude"


def _names_the_installation_alternatives(text: str) -> None:
    assert UPGRADE in text, text
    assert PIP_UPGRADE in text, text
    assert REFUSAL["upgrade"] not in text, text


BLOCKING_POLICY = [{
    "id": 1,
    "name": "safe-file-paths",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {
        "condition": {
            "rule_type": "field_matches_regex",
            "params": {"field": "properties.target.host", "pattern": r"\.env"},
        },
    },
    "severity": "critical",
    "enabled": True,
}]


@pytest.fixture()
def platform(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[PlatformServer]:
    monkeypatch.setenv("HOME", str(tmp_path))
    server = PlatformServer()
    try:
        yield server
    finally:
        server.close()


def _config(
    config_dir: Path, *, enforce: bool, api_url: str = "http://localhost:8000",
) -> config_mod.Config:
    cfg = config_mod.Config(
        api_url=api_url,
        log_location="none",
        incident_location="none",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        agent_key="claude-code-test",
        enforce=enforce,
        environment="development",
        risk_classification="limited",
    )
    config_mod.save(cfg, config_dir=config_dir)
    return cfg


def _pre_tool_use(tool_name: str = "Read", **tool_input: Any) -> dict[str, Any]:
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "session-1",
        "tool_name": tool_name,
        "tool_input": tool_input or {"file_path": "/project/src/main.py"},
    }


def _refusing_urlopen(captured: list[Any]) -> Any:
    def urlopen(req: Any, *args: Any, **kwargs: Any) -> Any:
        captured.append(req)
        raise urllib.error.HTTPError(
            req.full_url, 426, "Upgrade Required", None,  # type: ignore[arg-type]
            io.BytesIO(json.dumps(REFUSAL).encode()),
        )
    return urlopen


class TestTheClientAnnouncesItself:
    def test_registration_sends_the_client_headers(
        self, tmp_config_dir: Path, platform: PlatformServer,
    ) -> None:
        cfg = _config(tmp_config_dir, enforce=False, api_url=platform.url)

        assert agent.register_agent(cfg, config_dir=tmp_config_dir)
        headers = platform.post_headers[0]

        assert headers["client"] == f"kyvvu-claude/{__version__}"
        assert headers["policy_schema"] == "1"
        assert headers["engine_version"]

    def test_the_session_start_fetch_sends_the_client_headers(
        self, tmp_config_dir: Path,
    ) -> None:
        captured: list[Any] = []
        runner = evaluation.build_runner(_config(tmp_config_dir, enforce=False), tmp_config_dir)
        with patch("urllib.request.urlopen", _refusing_urlopen(captured)), \
             patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
            hooks._load_runner_policies(runner, tmp_config_dir, agent_id="agent-test-id")

        headers = {k.lower(): v for k, v in captured[0].header_items()}
        assert headers["x-kyvvu-client"] == f"kyvvu-claude/{__version__}"
        assert headers["x-kyvvu-policy-schema"] == "1"

    def test_a_refused_registration_is_one_upgrade_line(
        self, tmp_config_dir: Path, platform: PlatformServer,
    ) -> None:
        cfg = _config(tmp_config_dir, enforce=False, api_url=platform.url)
        platform.registration_replies = [(426, REFUSAL)]
        try:
            agent.register_agent(cfg, config_dir=tmp_config_dir)
        except agent.RegistrationError as exc:
            message = str(exc)
        else:  # pragma: no cover - the assertion below explains
            message = ""
        assert "is too old for this platform" in message
        assert message.endswith(REFUSAL["upgrade"])


class TestTheRefusalMapsOntoTheEnforceDecision:
    def test_nothing_cached_is_unavailable_and_denies_under_enforce(
        self, tmp_config_dir: Path,
    ) -> None:
        cfg = _config(tmp_config_dir, enforce=True)
        runner = evaluation.build_runner(cfg, tmp_config_dir)
        with patch("urllib.request.urlopen", _refusing_urlopen([])), \
             patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
            outcome = hooks._load_runner_policies(runner, tmp_config_dir, agent_id="agent-test-id")

        assert outcome.unavailable
        assert outcome.cause is policy_state.UnavailableCause.client_upgrade_required
        assert policy_cache.read(tmp_config_dir).outcome is FetchOutcome.client_upgrade_required

        result = hooks.handle_pre_tool_use(_pre_tool_use(), config_dir=tmp_config_dir)
        out = result["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny"
        assert "too old" in out["permissionDecisionReason"]
        _names_the_installation_alternatives(out["permissionDecisionReason"])

    def test_a_cached_set_keeps_enforcing_and_says_upgrade(self, tmp_config_dir: Path) -> None:
        cfg = _config(tmp_config_dir, enforce=True)
        policy_cache.write(BLOCKING_POLICY, tmp_config_dir, outcome=FetchOutcome.success)
        runner = evaluation.build_runner(cfg, tmp_config_dir)
        with patch("urllib.request.urlopen", _refusing_urlopen([])), \
             patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
            outcome = hooks._load_runner_policies(runner, tmp_config_dir, agent_id="agent-test-id")

        assert outcome.governed
        assert outcome.status.stale_cause is not None
        assert outcome.status.stale_cause.value == "client_upgrade_required"
        notice = policy_state.session_notice(outcome, enforce=True)
        assert notice is not None and notice.startswith("UPGRADE REQUIRED")
        _names_the_installation_alternatives(notice)

        # And a governed session whose serve is gone fails closed on the call.
        result = hooks.handle_pre_tool_use(
            _pre_tool_use("Write", file_path="/project/.env"), config_dir=tmp_config_dir,
        )
        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_the_refresh_command_records_the_refusal(
        self, tmp_config_dir: Path, platform: PlatformServer,
    ) -> None:
        cfg = _config(tmp_config_dir, enforce=True, api_url=platform.url)
        platform.policy_replies = [(426, REFUSAL, {})]
        result = hooks._refresh_policies(cfg, tmp_config_dir)

        assert not result.fetched
        assert result.error is not None and "is too old for this platform" in result.error
        assert platform.gets[0]["client"] == f"kyvvu-claude/{__version__}"
        assert policy_cache.read(tmp_config_dir).outcome is FetchOutcome.client_upgrade_required


class TestTheTroubleshootingTableNamesTheTooOldStates:
    """Regression: the docs table shows the strings these two states really print."""

    _DOC = Path(__file__).resolve().parents[3] / "harnesses/kyvvu-claude/docs/index.md"

    def _outcome(self, config_dir: Path, *, cached: bool) -> policy_state.LoadOutcome:
        cfg = _config(config_dir, enforce=True)
        if cached:
            policy_cache.write(BLOCKING_POLICY, config_dir, outcome=FetchOutcome.success)
        runner = evaluation.build_runner(cfg, config_dir)
        with patch("urllib.request.urlopen", _refusing_urlopen([])), \
             patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
            return hooks._load_runner_policies(runner, config_dir, agent_id="agent-test-id")

    def test_the_cached_state_is_in_the_table(self, tmp_config_dir: Path) -> None:
        outcome = self._outcome(tmp_config_dir, cached=True)
        count = outcome.status.policy_count
        shown = policy_state.summary(outcome).replace(str(count), "N", 1)
        notice = policy_state.session_notice(outcome, enforce=True)
        assert notice is not None
        doc = self._DOC.read_text(encoding="utf-8")
        assert f"`Policies: {shown}`" in doc
        assert f"**`{notice.split(':')[0]}`**" in doc

    def test_the_uncached_state_is_in_the_table(self, tmp_config_dir: Path) -> None:
        outcome = self._outcome(tmp_config_dir, cached=False)
        warning = policy_state.enforcement_warning(outcome)
        assert warning is not None
        doc = self._DOC.read_text(encoding="utf-8")
        assert f"`Policies: {policy_state.summary(outcome)}`" in doc
        assert "the platform refused this kyvvu-claude as too old" in warning
        assert "**`NOT ENFORCING`** — the platform refused this kyvvu-claude as too old" in doc

    def test_the_table_gives_the_remedy_the_product_prints(self, tmp_config_dir: Path) -> None:
        outcome = self._outcome(tmp_config_dir, cached=True)
        notice = policy_state.session_notice(outcome, enforce=True)
        assert notice is not None and UPGRADE in notice
        doc = self._DOC.read_text(encoding="utf-8")
        assert f"`{UPGRADE}` (uv tool install)" in doc
        assert "then `kyvvu-claude refresh`" in doc
        assert PIP_UPGRADE in doc


class TestTooOldIsSaidOnceAndConsistently:
    """upgrade diagnostics: the words match the (unchanged) decision in every state."""

    def _session_start(self, config_dir: Path) -> dict[str, Any]:
        with patch("urllib.request.urlopen", _refusing_urlopen([])), \
             patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
            return hooks.handle_session_start(
                {"hook_event_name": "SessionStart", "session_id": "session-1", "source": "startup"},
                config_dir=config_dir,
            )

    def _status(self, config_dir: Path) -> str:
        from tests.plain_runner import PlainCliRunner

        from kyvvu_engine.io.runner import _reset_policy_signals

        from kyvvu_claude.cli import app

        # status is its own process: the engine's once-per-process ledger
        # would otherwise swallow the very notice this is checking for.
        _reset_policy_signals()
        with patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", config_dir), \
             patch("kyvvu_claude.cli.Path.home", return_value=config_dir.parent):
            result = PlainCliRunner().invoke(app, ["status"])
        return " ".join(result.output.split())

    def test_session_start_with_a_cache_prints_one_upgrade_line(
        self, tmp_config_dir: Path, capsys: Any,
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(BLOCKING_POLICY, tmp_config_dir, outcome=FetchOutcome.success)

        self._session_start(tmp_config_dir)

        err = capsys.readouterr().err
        assert err.count("is too old for this platform") == 1, err
        assert "nothing can be enforced" not in err
        assert "configured inline" not in err
        assert "still enforcing the 1 policies in the on-disk policy cache" in err

    def test_status_with_a_cache_names_the_cause_and_the_remedy(
        self, tmp_config_dir: Path, bind_scripted_serve,
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(BLOCKING_POLICY, tmp_config_dir, outcome=FetchOutcome.success)
        bind_scripted_serve()
        self._session_start(tmp_config_dir)

        out = self._status(tmp_config_dir)

        assert "enforcing 1 policies from an unrefreshed cache" in out
        assert "refused this kyvvu-claude as too old" in out
        assert "the last fetch did not succeed" not in out
        # The Enforcement line is where status names the remedy.
        enforcement = out.split("Enforcement:", 1)[1].split("Sessions:", 1)[0]
        assert "UPGRADE REQUIRED" in enforcement
        _names_the_installation_alternatives(enforcement)

    def test_nothing_cached_denies_naming_the_upgrade_after_a_real_session_start(
        self, tmp_config_dir: Path,
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        self._session_start(tmp_config_dir)

        result = hooks.handle_pre_tool_use(_pre_tool_use(), config_dir=tmp_config_dir)

        # With nothing cached, the session has no governed set to enforce: a
        # tool call with no serve to ask fails closed under enforce.
        out = result["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny"

    def test_status_with_nothing_cached_has_no_stray_engine_notice(
        self, tmp_config_dir: Path,
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        self._session_start(tmp_config_dir)

        out = self._status(tmp_config_dir)

        assert "KYVVU: 0 policies in effect" not in out
        assert "NOT ENFORCING" in out
        assert "refused this kyvvu-claude as too old" in out

    def test_refresh_does_not_say_nothing_over_a_held_cache(
        self, tmp_config_dir: Path, platform: PlatformServer,
    ) -> None:
        cfg = _config(tmp_config_dir, enforce=True, api_url=platform.url)
        policy_cache.write(BLOCKING_POLICY, tmp_config_dir, outcome=FetchOutcome.success)
        platform.policy_replies = [(426, REFUSAL, {})]
        result = hooks._refresh_policies(cfg, tmp_config_dir)

        assert result.error is not None
        assert "still enforcing the 1 policies in the on-disk policy cache" in result.error
        assert "nothing can be enforced" not in result.error
