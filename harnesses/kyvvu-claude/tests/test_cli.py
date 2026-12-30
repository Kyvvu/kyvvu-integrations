"""Tests for kyvvu_claude.cli — CLI commands."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
import typer

from tests._platform_server import PlatformServer
from tests.plain_runner import PlainCliRunner

from kyvvu_claude import config as config_mod
from kyvvu_claude.cli import _do_install_hooks, app
from kyvvu_claude.session_handlers import RefreshResult

runner = PlainCliRunner()


@pytest.fixture()
def platform() -> Iterator[PlatformServer]:
    server = PlatformServer()
    try:
        yield server
    finally:
        server.close()



def _refreshed(count: int) -> RefreshResult:
    """A successful, persisted refresh of *count* policies.

    ``_refresh_policies`` returns a :class:`RefreshResult` rather than an int
    since non-enforcement reporting: a fetch that succeeds and fails to *cache* is neither a
    success nor a fetch failure, and reporting it as either was wrong at four
    separate surfaces.
    """
    return RefreshResult(count=count, fetched=True, persisted=True)


class TestInitCommand:
    """kyvvu-claude init tests."""

    def test_setup_names_connect_for_credentials(self) -> None:
        with (
            patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config()),
            patch("kyvvu_claude.cli.typer.prompt", return_value=""),
        ):
            result = runner.invoke(app, ["setup"], input="\n")
        assert result.exit_code == 5, result.output
        assert "kyvvu connect" in result.output

    def test_init_one_paste_installs_hooks(
        self, tmp_path: Path, platform: PlatformServer,
    ) -> None:
        """One-paste setup registers and always installs the hooks.

        With ``--api-url`` and the key pasted on stdin, WP2's setup asks nothing
        else, enforces by default and installs the hooks unconditionally — there
        is no hook-install prompt any more.
        """
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.config_mod.save"),
            patch("kyvvu_claude.cli.register_agent", return_value="agent-123"),
            patch("kyvvu_claude.cli._refresh_policies", return_value=_refreshed(5)),
            patch("kyvvu_claude.cli._run_history_report"),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            # The key is the only prompt; --api-url comes from the flag.
            result = runner.invoke(
                app, ["setup", "--api-url", platform.url],
                input="KvKey-test\n",
            )

        assert result.exit_code == 0, result.output
        assert "Success" in result.output
        assert "Hooks installed" in result.output
        settings_path = tmp_path / ".claude" / "settings.json"
        assert settings_path.exists()

    def test_init_with_api_key_flag_asks_nothing(
        self, tmp_path: Path, platform: PlatformServer,
    ) -> None:
        """With the key supplied, setup prompts for nothing and still installs hooks."""
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.config_mod.save"),
            patch("kyvvu_claude.cli.register_agent", return_value="agent-123"),
            patch("kyvvu_claude.cli._refresh_policies", return_value=_refreshed(5)),
            patch("kyvvu_claude.cli._run_history_report"),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(
                app,
                ["setup", "--api-url", platform.url, "--api-key", "KvKey-test"],
                input="",
            )

        assert result.exit_code == 0, result.output
        assert "Success" in result.output
        assert "Hooks installed" in result.output
        settings_path = tmp_path / ".claude" / "settings.json"
        assert settings_path.exists()


class TestInitRegistrationPolicies:
    """Registration policy evaluation during init."""

    def test_init_registration_policy_warns_in_monitor_mode(
        self, tmp_path: Path, platform: PlatformServer,
    ) -> None:
        """Registration policy violation in monitor mode shows warning but continues."""

        # A registration policy that will fail (requires owner_id to be non-empty)
        policies = [
            {
                "id": 10,
                "name": "require-owner",
                "enforcement_point": "agent_registration",
                "rule_type": "field_not_empty",
                "params": {"field": "owner_id"},
                "severity": "high",
                "enabled": True,
            }
        ]

        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.config_mod.save"),
            patch("kyvvu_claude.cli.register_agent", return_value="agent-warn"),
            patch("kyvvu_claude.cli._refresh_policies", return_value=_refreshed(1)),
            patch("kyvvu_claude.cli._load_policy_cache", return_value=policies),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            # enforce=n, install_hooks=n (log/incident location+format all empty/kv)
            result = runner.invoke(
                app, ["setup"],
                input=f"{platform.url}\nKvKey-test\n\nkv\n\n\nn\nn\n",
            )

        assert result.exit_code == 0
        assert "Success" in result.output

    def test_init_registration_policy_blocks_in_enforce_mode(
        self, tmp_path: Path, platform: PlatformServer,
    ) -> None:
        """Registration policy violation in enforce mode blocks init."""

        # A critical registration policy that will fail
        policies = [
            {
                "id": 10,
                "name": "require-owner",
                "enforcement_point": "agent_registration",
                "rule_type": "field_not_empty",
                "params": {"field": "owner_id"},
                "severity": "critical",
                "enabled": True,
            }
        ]

        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.config_mod.save"),
            patch("kyvvu_claude.cli.register_agent", return_value="agent-block"),
            patch("kyvvu_claude.cli._refresh_policies", return_value=_refreshed(1)),
            patch("kyvvu_claude.cli._load_policy_cache", return_value=policies),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            # enforce=y (log/incident location+format all empty/kv)
            result = runner.invoke(
                app, ["setup"],
                input=f"{platform.url}\nKvKey-test\n\nkv\n\n\ny\n",
            )

        assert result.exit_code == 1
        assert "VIOLATION" in result.output
        assert "require-owner" in result.output


class TestInstallHooksCommand:
    """kyvvu-claude install-hooks tests."""

    def test_install_hooks_writes_settings(self, tmp_path: Path) -> None:
        settings_path = tmp_path / ".claude" / "settings.json"

        with (
            patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config(agent_id="test")),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path / ".kyvvu-claude"),
        ):
            result = runner.invoke(app, ["hooks", "install"])

        assert result.exit_code == 0
        assert settings_path.exists()
        settings = json.loads(settings_path.read_text())
        assert "hooks" in settings
        assert "PreToolUse" in settings["hooks"]
        assert "PostToolUse" in settings["hooks"]
        assert "SessionStart" in settings["hooks"]
        assert "SessionEnd" in settings["hooks"]

    def test_install_hooks_merges_with_existing(self, tmp_path: Path) -> None:
        settings_path = tmp_path / ".claude" / "settings.json"
        settings_path.parent.mkdir(parents=True)
        existing: dict[str, Any] = {
            "hooks": {
                "PreToolUse": [
                    {"matcher": "", "hooks": [{"type": "command", "command": "other-tool hook"}]}
                ]
            },
            "other_setting": True,
        }
        settings_path.write_text(json.dumps(existing))

        with (
            patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config(agent_id="test")),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path / ".kyvvu-claude"),
        ):
            result = runner.invoke(app, ["hooks", "install"])

        assert result.exit_code == 0
        settings = json.loads(settings_path.read_text())
        # Should keep existing hook AND add kyvvu-claude hook
        assert len(settings["hooks"]["PreToolUse"]) == 2
        assert settings["other_setting"] is True

    def test_install_hooks_replaces_existing_kyvvu(self, tmp_path: Path) -> None:
        settings_path = tmp_path / ".claude" / "settings.json"
        settings_path.parent.mkdir(parents=True)
        existing: dict[str, Any] = {
            "hooks": {
                "PreToolUse": [
                    {"matcher": "", "hooks": [{"type": "command", "command": "kyvvu-claude hook", "timeout": 5}]}
                ]
            }
        }
        settings_path.write_text(json.dumps(existing))

        with (
            patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config(agent_id="test")),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path / ".kyvvu-claude"),
        ):
            result = runner.invoke(app, ["hooks", "install"])

        assert result.exit_code == 0
        settings = json.loads(settings_path.read_text())
        # Should have replaced (not duplicated) the kyvvu-claude hook
        assert len(settings["hooks"]["PreToolUse"]) == 1


class TestUninstallHooksCommand:
    """kyvvu-claude uninstall-hooks tests."""

    def test_uninstall_removes_kyvvu_hooks_only(self, tmp_path: Path) -> None:
        settings_path = tmp_path / ".claude" / "settings.json"
        settings_path.parent.mkdir(parents=True)
        existing: dict[str, Any] = {
            "hooks": {
                "PreToolUse": [
                    {"matcher": "", "hooks": [{"type": "command", "command": "other-tool hook"}]},
                    {"matcher": "", "hooks": [{"type": "command", "command": "kyvvu-claude hook"}]},
                ]
            }
        }
        settings_path.write_text(json.dumps(existing))

        with patch("kyvvu_claude.cli.Path.home", return_value=tmp_path):
            result = runner.invoke(app, ["hooks", "remove"])

        assert result.exit_code == 0
        settings = json.loads(settings_path.read_text())
        # Only the non-kyvvu hook should remain
        assert len(settings["hooks"]["PreToolUse"]) == 1
        assert "other-tool" in settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]


class TestStatusCommand:
    """kyvvu-claude status tests."""

    def test_status_shows_info(self, tmp_path: Path) -> None:
        with (
            patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config(
                agent_id="agent-123",
                api_url="http://localhost:8000",
                api_key="KvKey-test-long-enough",
                enforce=True,
            )),
            patch("kyvvu_claude.cli._load_policy_cache", return_value=[{"name": "test"}]),
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            _do_install_hooks()
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 0
        assert "agent-123" in result.output
        assert "enforce" in result.output
        assert "Log location" in result.output
        assert "Hooks:        installed" in result.output

    def test_status_names_each_missing_or_misdirected_event(self, tmp_path: Path) -> None:
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            settings_path = _do_install_hooks()
            settings = json.loads(settings_path.read_text())
            del settings["hooks"]["SessionEnd"]
            settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"] = "other-tool hook"
            settings["hooks"]["PostToolUse"][0]["matcher"] = "Bash"
            settings_path.write_text(json.dumps(settings))

            result = runner.invoke(app, ["status"])

        assert result.exit_code == 1
        for event_name in ("SessionEnd", "PreToolUse", "PostToolUse"):
            assert f"{event_name}: missing or not wired" in result.output
        for event_name in ("SessionStart", "SubagentStart", "SubagentStop"):
            assert f"{event_name}: missing or not wired" not in result.output

    def test_status_without_settings_fails_and_names_all_events(self, tmp_path: Path) -> None:
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(app, ["status"])

        assert result.exit_code == 1
        for event_name in (
            "PreToolUse", "PostToolUse", "SessionStart", "SessionEnd",
            "SubagentStart", "SubagentStop",
        ):
            assert f"{event_name}: missing or not wired" in result.output


class TestPoliciesCommand:
    """kyvvu-claude policies tests."""

    def test_policies_shows_table(self) -> None:
        policies = [
            {
                "name": "test-policy", "rule_type": "field_matches_regex",
                "enforcement_point": "step_execution", "severity": "high", "enabled": True,
            }
        ]
        with patch("kyvvu_claude.cli._load_policy_cache", return_value=policies):
            result = runner.invoke(app, ["policies"])
        assert result.exit_code == 0
        assert "test-policy" in result.output

    def test_policies_empty(self) -> None:
        with patch("kyvvu_claude.cli._load_policy_cache", return_value=[]):
            result = runner.invoke(app, ["policies"])
        assert result.exit_code == 0
        assert "No policies cached" in result.output


class TestLocalSetupManifest:
    """`setup --local` enforces one manifest on disk, with no stale copy."""

    # A one-policy manifest that denies Read — the opposite of the bundled
    # manifest, which allows it. If a session denies Read, it is enforcing this
    # manifest and not the bundled one or a cached copy of it.
    _DENY_READ_MANIFEST = """\
name: "Deny Read"
version: "1.0.0"
policies:
  - name: "No file reads"
    enforcement_point: step_execution
    severity: critical
    rule_type: not
    params:
      condition:
        rule_type: field_matches_regex
        params:
          field: step_name
          pattern: "^Read$"
"""

    def _pre_read(self, config_dir: Path) -> str | None:
        from kyvvu_claude.session_handlers import handle_hook

        event = json.dumps({
            "hook_event_name": "PreToolUse",
            "session_id": "local-manifest-session",
            "tool_name": "Read",
            "tool_input": {"file_path": "/project/README.md"},
        })
        result = handle_hook(stdin_data=event, config_dir=config_dir)
        output = result.get("hookSpecificOutput")
        if not isinstance(output, dict):
            return None
        decision = output.get("permissionDecision")
        return decision if isinstance(decision, str) else None

    def test_local_manifest_is_enforced_with_no_stale_copy(self, tmp_path: Path) -> None:
        """`--local --manifest FILE` enforces FILE directly, not a copy of it.

        The manifest stays where it is: ``policy_file`` names it and the cache
        is seeded from the same load, so a session enforces exactly the file on
        disk. Replacing the packaged manifest with one that denies Read makes a
        Read denied, which the bundled manifest would allow.
        """
        config_dir = tmp_path / ".kyvvu-claude"
        manifest = tmp_path / "deny-read.yaml"
        manifest.write_text(self._DENY_READ_MANIFEST, encoding="utf-8")

        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", config_dir),
            patch("kyvvu_claude.cli._ensure_sidecar_running"),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(
                app, ["setup", "--local", "--manifest", str(manifest)],
            )
            assert result.exit_code == 0, result.output

            cfg = config_mod.load(config_dir)
            # One source of truth: policy_file names the real manifest, and no
            # copy of the YAML was written beside the config.
            assert cfg.policy_file == str(manifest.resolve())
            copies = list(config_dir.glob("*.yaml")) + list(config_dir.glob("*.yml"))
            assert copies == []
            assert "Enforcing the Deny Read manifest (1 policies)" in " ".join(result.output.split())

            assert self._pre_read(config_dir) == "deny"

    def test_manifest_name_with_brackets_is_printed_as_written(self, tmp_path: Path) -> None:
        """A name is text, not console markup."""
        manifest = tmp_path / "odd.yaml"
        manifest.write_text(
            self._DENY_READ_MANIFEST.replace("Deny Read", "Deny [/] [Read]"), encoding="utf-8"
        )

        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path / ".kyvvu-claude"),
            patch("kyvvu_claude.cli._ensure_sidecar_running"),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(app, ["setup", "--local", "--manifest", str(manifest)])

        assert result.exit_code == 0, result.output
        assert "Deny [/] [Read] manifest" in " ".join(result.output.split())

    @pytest.fixture(autouse=True)
    def _serve(self, bind_scripted_serve) -> None:
        """Route the hooks through the scripted session serve."""
        bind_scripted_serve()

    def test_local_default_manifest_allows_read(self, tmp_path: Path) -> None:
        """With no `--manifest`, the bundled manifest is enforced (Read allowed)."""
        from kyvvu_claude import bundled_manifest_path

        config_dir = tmp_path / ".kyvvu-claude"
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", config_dir),
            patch("kyvvu_claude.cli._ensure_sidecar_running"),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(app, ["setup", "--local"])
            assert result.exit_code == 0, result.output
            assert "Enforcing the Claude Code Safety manifest" in " ".join(result.output.split())

            cfg = config_mod.load(config_dir)
            assert cfg.policy_file == str(bundled_manifest_path().resolve())
            status = runner.invoke(app, ["status"])
            assert status.exit_code == 0, status.output
            assert "19 local" in status.output
            assert str(bundled_manifest_path()) in "".join(status.output.split())
            assert "cached" not in status.output
            assert "workspace-wide" not in status.output
            assert self._pre_read(config_dir) is None

    def test_manifest_without_local_is_rejected(self, tmp_path: Path) -> None:
        """`--manifest` applies only to `--local`; otherwise setup refuses it."""
        manifest = tmp_path / "m.yaml"
        manifest.write_text(self._DENY_READ_MANIFEST, encoding="utf-8")
        with (
            patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
            patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
        ):
            result = runner.invoke(
                app,
                ["setup", "--manifest", str(manifest), "--api-key", "KvKey-test"],
            )
        assert result.exit_code != 0
        assert "--manifest applies only to --local" in result.output


@pytest.mark.parametrize("host_url", ["https://platform.kyvvu.com", "https://other.example.test"])
@pytest.mark.parametrize("agent", [None, "project-agent"])
def test_host_setup_gets_credentials_from_provider(tmp_path, host_url, agent, monkeypatch):
    """The plugin calls the host's provider without importing its package."""
    from unittest.mock import Mock
    if agent:
        monkeypatch.setenv("KV_AGENT_KEY", agent)
    else:
        monkeypatch.delenv("KV_AGENT_KEY", raising=False)
    host = typer.Typer()
    provider = Mock(return_value="provided-agent-key")
    @host.callback()
    def root(ctx: typer.Context):
        ctx.meta["kyvvu.connect"] = provider
        ctx.meta["kyvvu.api_url"] = lambda: host_url
    host.add_typer(app, name="claude")
    with (
        patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", tmp_path),
        patch("kyvvu_claude.cli.config_mod.load", return_value=config_mod.Config()),
        patch("kyvvu_claude.cli.config_mod.save") as save,
        patch("kyvvu_claude.cli.register_agent", return_value="agent-123"),
        patch("kyvvu_claude.cli._refresh_policies", return_value=_refreshed(0)),
        patch("kyvvu_claude.cli._run_history_report"),
        patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
    ):
        result = runner.invoke(host, ["claude", "setup"])
    assert result.exit_code == 0, result.output
    provider.assert_called_once_with(api_url=host_url, agent_key=save.call_args.args[0].agent_key)
    assert save.call_args.args[0].api_key == "provided-agent-key"
    if agent:
        assert save.call_args.args[0].agent_key == agent


@pytest.mark.parametrize(('options', 'env_value', 'expected'), [
    ([], None, 'development'),
    (['--environment', 'staging'], None, 'staging'),
    ([], 'qa', 'qa'),
])
def test_local_setup_environment(tmp_path, monkeypatch, options, env_value, expected):
    monkeypatch.setattr(config_mod, 'CONFIG_DIR', tmp_path)
    monkeypatch.setattr(config_mod, 'CONFIG_FILE', tmp_path / 'config.json')
    if env_value:
        monkeypatch.setenv('KV_ENVIRONMENT', env_value)
    else:
        monkeypatch.delenv('KV_ENVIRONMENT', raising=False)
    result = runner.invoke(app, ['setup', '--local', *options])
    assert result.exit_code == 0, result.output
    assert config_mod.load().environment == expected
