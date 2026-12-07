"""The installed Claude integration is operated through ``kyvvu-claude``."""

from __future__ import annotations

import json
import os
import re
import subprocess
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import typer

from kyvvu_claude.cli import app
from kyvvu_claude import config as claude_config
from kyvvu_claude.config import Config
from tests._platform_server import PlatformServer
from tests.plain_runner import PlainCliRunner


runner = PlainCliRunner()
API_KEY = "KvKey-claude-plugin-test"
AGENT_ID = "agent_3f9c2a7b1d4e6f80"
HOOK_EVENTS = (
    "PreToolUse", "PostToolUse", "SessionStart", "SessionEnd",
    "SubagentStart", "SubagentStop",
)
KEY_PROMPT = re.compile(
    r"(?im)^[ \t]*(?:Enter[ \t]+)?(?:Kyvvu[ \t]+)?API[ -]key[^\n]*:[ \t]*$"
)


@pytest.fixture()
def isolated_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep both commands' configuration and Claude settings under one test home."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(claude_config, "CONFIG_DIR", home / ".kyvvu-claude")
    monkeypatch.setattr(claude_config, "CONFIG_FILE", home / ".kyvvu-claude" / "config.json")
    for name in ("KV_API_KEY", "KV_API_URL", "KV_AGENT_KEY", "KV_ENVIRONMENT"):
        monkeypatch.delenv(name, raising=False)
    return home


@pytest.fixture()
def platform() -> Iterator[PlatformServer]:
    server = PlatformServer()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture()
def registered_agent(isolated_home: Path, platform: PlatformServer) -> Config:
    config = Config(
        api_url=platform.url,
        api_key=API_KEY,
        agent_id=AGENT_ID,
        agent_key="claude-code-plugin-test",
    )
    claude_config.save(config)
    return config


def _hook_commands(settings: dict[str, Any]) -> list[str]:
    return [
        hook["command"]
        for matchers in settings.get("hooks", {}).values()
        for matcher in matchers
        for hook in matcher.get("hooks", [])
        if hook.get("type") == "command"
    ]


CLI_SESSION = "kyvvu-auth-access-token-not-an-agent-key"


def _save_cli_login(platform: PlatformServer) -> None:
    """Write the TOML section produced by ``kyvvu login``.

    ``[cli].api_key`` holds the dashboard session's access token, which the
    platform refuses as an agent key.
    """
    (Path.home() / ".kyvvu").mkdir(exist_ok=True)
    (Path.home() / ".kyvvu" / "config.toml").write_text(
        f'[cli]\napi_key = "{CLI_SESSION}"\napi_url = "http://127.0.0.1:1"\n',
        encoding="utf-8",
    )


def test_setup_ignores_cli_login_and_uses_its_own_saved_url(
    isolated_home: Path, platform: PlatformServer,
) -> None:
    """The ``kyvvu login`` token is not an agent key, so setup still asks for one."""
    _save_cli_login(platform)
    claude_config.save(Config(api_url=platform.url))

    result = runner.invoke(app, ["setup"], input=API_KEY + "\n" + "\n" * 12)

    assert result.exit_code == 0, result.output
    assert KEY_PROMPT.search(result.output) is not None
    assert platform.post_authorizations == [f"Bearer {API_KEY}"]
    assert claude_config.load().api_url == platform.url
    assert claude_config.load().api_key == API_KEY
    assert "from kyvvu login" not in result.output


def test_setup_names_the_option_when_the_url_came_from_it(
    isolated_home: Path, platform: PlatformServer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("KV_API_KEY", API_KEY)

    result = runner.invoke(
        app, ["setup", "--api-url", platform.url], input="\n" * 12,
    )

    assert result.exit_code == 0, result.output
    assert f"Kyvvu API URL: {platform.url} (from --api-url / KV_API_URL)" in result.output


def test_setup_uses_its_saved_url_and_reports_a_registration_warning(
    isolated_home: Path, platform: PlatformServer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The login made by ``kyvvu login`` supplies the URL; KV_API_KEY the key."""
    _save_cli_login(platform)
    claude_config.save(Config(api_url=platform.url))
    monkeypatch.setenv("KV_API_KEY", API_KEY)
    platform.policy_replies = [(200, [{
        "id": 1,
        "name": "owner required",
        "enforcement_point": "agent_registration",
        "rule_type": "field_not_empty",
        "params": {"field": "owner_id"},
        "severity": "medium",
        "enabled": True,
    }], {"X-Kyvvu-Agent-Id": AGENT_ID})]

    result = runner.invoke(app, ["setup"], input="\n" * 12)

    assert result.exit_code == 0, result.output
    assert platform.post_authorizations == [f"Bearer {API_KEY}"]
    assert platform.posts[0]["agent_key"].startswith("claude-code-")
    assert "owner required" in result.output
    assert claude_config.load().agent_id == AGENT_ID
    assert claude_config.load().api_url == platform.url
    assert API_KEY not in result.output
    assert KEY_PROMPT.search(result.output) is None


def test_setup_blocks_a_registration_that_violates_an_enforced_policy(
    isolated_home: Path, platform: PlatformServer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _save_cli_login(platform)
    claude_config.save(Config(api_url=platform.url))
    monkeypatch.setenv("KV_API_KEY", API_KEY)
    platform.policy_replies = [(200, [{
        "id": 1,
        "name": "owner required",
        "enforcement_point": "agent_registration",
        "rule_type": "field_not_empty",
        "params": {"field": "owner_id"},
        "severity": "critical",
        "enabled": True,
    }], {"X-Kyvvu-Agent-Id": AGENT_ID})]

    # Supply the user's answer to the enforcement confirmation without tying
    # it to the ordering of unrelated setup questions.
    def confirm_enforcement(prompt: str, **kwargs: Any) -> bool:
        if "enforc" in prompt.lower():
            return True
        return False

    monkeypatch.setattr(typer, "confirm", confirm_enforcement)
    result = runner.invoke(app, ["setup"], input="\n" * 12)

    assert platform.post_authorizations == [f"Bearer {API_KEY}"]
    assert result.exit_code == 1, result.output
    assert "owner required" in result.output
    assert "block" in result.output.lower()


def test_setup_reports_rejected_platform_registration_without_claiming_success(
    isolated_home: Path, platform: PlatformServer, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _save_cli_login(platform)
    claude_config.save(Config(api_url=platform.url))
    monkeypatch.setenv("KV_API_KEY", API_KEY)
    platform.registration_replies = [(403, {"detail": "registration forbidden for this key"})]

    result = runner.invoke(app, ["setup"], input="\n" * 12)

    assert len(platform.posts) == 1
    assert result.exit_code == 5, result.output
    assert "403" in result.output or "registration forbidden" in result.output.lower()
    assert "success" not in result.output.lower()
    assert claude_config.load().agent_id is None


def test_setup_prompts_for_a_key_when_there_is_no_saved_login(
    isolated_home: Path, platform: PlatformServer,
) -> None:
    result = runner.invoke(
        app, ["setup", "--api-url", platform.url],
        input=API_KEY + "\n" + "\n" * 12,
    )

    assert result.exit_code == 0, result.output
    assert KEY_PROMPT.search(result.output) is not None
    assert platform.post_authorizations == [f"Bearer {API_KEY}"]
    assert claude_config.load().agent_id == AGENT_ID
    assert API_KEY not in result.output


def test_setup_replaces_the_old_init_command(isolated_home: Path) -> None:
    result = runner.invoke(app, ["init"])

    assert result.exit_code == 2, result.output
    assert "No such command 'init'" in result.output


def test_status_shows_the_registered_agent_and_hook_state(
    isolated_home: Path, registered_agent: Config,
) -> None:
    install = runner.invoke(app, ["hooks", "install"])
    assert install.exit_code == 0, install.output

    result = runner.invoke(app, ["status"])

    assert result.exit_code == 0, result.output
    assert AGENT_ID in result.output
    assert "installed" in result.output.lower()


def test_refresh_fetches_policies_for_the_registered_agent(
    registered_agent: Config, platform: PlatformServer,
) -> None:
    platform.policy_replies = [(200, [{
        "id": 1,
        "name": "approved tools",
        "enforcement_point": "step_execution",
        "rule_type": "field_in_list",
        "params": {"field": "step_name", "values": ["approved"]},
        "severity": "high",
        "enabled": True,
    }], {"X-Kyvvu-Agent-Id": AGENT_ID})]

    result = runner.invoke(app, ["refresh"])

    assert result.exit_code == 0, result.output
    assert "1 polic" in result.output.lower()
    assert platform.gets
    assert platform.gets[0]["authorization"] == f"Bearer {API_KEY}"
    assert "approved tools" in (
        claude_config.CONFIG_DIR / "policy_cache.json"
    ).read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "value", "attribute", "expected"),
    [
        ("enforce", "true", "enforce", True),
        ("fail-mode", "closed", "fail_mode", "closed"),
        ("log-location", "stdout", "log_location", "stdout"),
        ("log-format", "json", "log_format", "json"),
        ("incident-location", "none", "incident_location", "none"),
        ("incident-format", "json", "incident_format", "json"),
        ("environment", "staging", "environment", "staging"),
        ("owner", "owner@kyvvu.com", "owner_id", "owner@kyvvu.com"),
        ("agent-key", "claude-code-changed", "agent_key", "claude-code-changed"),
        ("api-key", "KvKey-claude-rotated", "api_key", "KvKey-claude-rotated"),
        ("api-url", "platform-url", "api_url", "platform-url"),
    ],
    ids=[
        "enforcement mode", "failure mode", "log destination", "log format",
        "incident destination", "incident format", "environment", "owner",
        "agent key", "API key", "platform URL",
    ],
)
def test_set_saves_an_option_used_by_claude_hooks(
    registered_agent: Config, platform: PlatformServer,
    name: str, value: str, attribute: str, expected: object,
) -> None:
    if name == "api-url":
        value = platform.url
        expected = platform.url
        registered_agent.api_url = "http://127.0.0.1:9"
        claude_config.save(registered_agent)

    result = runner.invoke(app, ["set", name, value])

    assert result.exit_code == 0, result.output
    assert getattr(claude_config.load(), attribute) == expected
    if name == "api-key":
        assert value not in result.output


def test_set_template_file_saves_a_loadable_template(
    registered_agent: Config, tmp_path: Path,
) -> None:
    template = tmp_path / "custom.template.yaml"
    template.write_text(
        'name: custom\nversion: "1.0"\nrules:\n'
        '  - id: all\n    match: {}\n    behavior: {kind: "step.unknown"}\n',
        encoding="utf-8",
    )

    result = runner.invoke(app, ["set", "template-file", str(template)])

    assert result.exit_code == 0, result.output
    assert claude_config.load().template_file == str(template)


def test_set_template_file_rejects_an_unloadable_file(
    registered_agent: Config, tmp_path: Path,
) -> None:
    # A malformed template must fail ``set`` with the load error, not be saved
    # and surface only on the first governed tool call.
    bad = tmp_path / "broken.yaml"
    bad.write_text("name: broken\nversion: '1.0'\n", encoding="utf-8")  # no rules

    result = runner.invoke(app, ["set", "template-file", str(bad)])

    assert result.exit_code != 0
    assert claude_config.load().template_file == ""


@pytest.mark.parametrize("project", [False, True], ids=["user settings", "project settings"])
def test_hooks_install_writes_executable_commands_for_each_event(
    isolated_home: Path, registered_agent: Config,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, project: bool,
) -> None:
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    args = ["hooks", "install", *(["--project"] if project else [])]

    result = runner.invoke(app, args)

    settings_path = (project_dir if project else isolated_home) / ".claude" / "settings.json"
    assert result.exit_code == 0, result.output
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    for event in HOOK_EVENTS:
        commands = [
            hook["command"]
            for matcher in settings["hooks"][event]
            for hook in matcher["hooks"]
        ]
        assert commands
        for command in commands:
            # The installed command is the console script path plus the event
            # name as an argument.
            script_text, _, event_arg = command.rpartition(" ")
            assert event_arg == event
            executable = Path(script_text)
            assert executable.is_absolute()
            assert executable.name == "kyvvu-claude-hook"
            assert executable.is_file()
            assert os.access(executable, os.X_OK)


def test_installed_hook_command_returns_a_pre_tool_decision(
    registered_agent: Config, monkeypatch: pytest.MonkeyPatch,
) -> None:
    registered_agent.enforce = True
    registered_agent.fail_mode = "closed"
    claude_config.save(registered_agent)
    install = runner.invoke(app, ["hooks", "install"])
    assert install.exit_code == 0, install.output
    settings_path = Path.home() / ".claude" / "settings.json"
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    installed_command = settings["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    # The installed command is the console script path followed by the event name.
    script_text, _, event_arg = installed_command.rpartition(" ")
    assert event_arg == "PreToolUse"
    assert Path(script_text).is_absolute()
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "claude-plugin-hook-test",
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/README.md"},
    }

    # The installed command is the Python console script, which derives the
    # config dir from $HOME and decides in-process. A session that never went
    # through SessionStart has no recorded task, so under fail_mode=closed the
    # PreToolUse is denied.
    completed = subprocess.run(  # noqa: S603 - fixed argv, installed command
        [script_text, event_arg],
        input=json.dumps(event),
        capture_output=True,
        text=True,
    )

    assert completed.returncode == 0, completed.stderr
    decision = json.loads(completed.stdout)["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert decision["permissionDecisionReason"]


@pytest.mark.parametrize("project", [False, True], ids=["user settings", "project settings"])
def test_hooks_remove_preserves_unrelated_hooks(
    isolated_home: Path, registered_agent: Config,
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, project: bool,
) -> None:
    project_dir = tmp_path / "project"
    project_dir.mkdir()
    settings_path = (project_dir if project else isolated_home) / ".claude" / "settings.json"
    monkeypatch.chdir(project_dir)
    args = ["hooks", "install", *(["--project"] if project else [])]
    install = runner.invoke(app, args)
    assert install.exit_code == 0, install.output
    settings = json.loads(settings_path.read_text(encoding="utf-8"))
    installed_commands = set(_hook_commands(settings))
    assert installed_commands
    settings["hooks"]["PreToolUse"].append({
        "matcher": "", "hooks": [{"type": "command", "command": "other-tool hook"}],
    })
    settings["theme"] = "dark"
    settings_path.write_text(json.dumps(settings), encoding="utf-8")

    args = ["hooks", "remove", *(["--project"] if project else [])]
    result = runner.invoke(app, args)

    assert result.exit_code == 0, result.output
    remaining = json.loads(settings_path.read_text(encoding="utf-8"))
    assert remaining["theme"] == "dark"
    remaining_commands = _hook_commands(remaining)
    assert remaining_commands == ["other-tool hook"]
    assert not installed_commands.intersection(remaining_commands)


def test_plugin_reports_registration_and_hook_readiness(
    isolated_home: Path, registered_agent: Config,
) -> None:
    from kyvvu_claude import plugin

    assert AGENT_ID in plugin.status()
    assert plugin.doctor()["status"] == "fail"
    result = runner.invoke(app, ["hooks", "install"])
    assert result.exit_code == 0, result.output
    assert plugin.doctor()["status"] == "ok"
    assert AGENT_ID in plugin.doctor()["detail"]


@pytest.mark.parametrize("settings", [None, {}, {"hooks": {"PreToolUse": [
    {"hooks": [{"type": "command", "command": "other-tool hook"}]}],
}}])
def test_doctor_is_informational_before_setup(isolated_home, monkeypatch, settings):
    from kyvvu_claude import plugin

    monkeypatch.chdir(isolated_home)
    path = isolated_home / ".claude" / "settings.json"
    if settings is not None:
        path.parent.mkdir()
        path.write_text(json.dumps(settings), encoding="utf-8")

    check = plugin.doctor()
    assert check["status"] == "info", check
    assert "not set up" in check["detail"]


def test_doctor_warns_for_incomplete_configuration(isolated_home, monkeypatch):
    from kyvvu_claude import plugin

    monkeypatch.chdir(isolated_home)
    claude_config.save(Config(agent_key="incomplete-setup"))

    assert plugin.doctor()["status"] == "warn"


@pytest.mark.parametrize("project", [False, True])
def test_doctor_warns_for_hooks_without_registration(isolated_home, tmp_path, monkeypatch, project):
    from kyvvu_claude import plugin

    project_dir = tmp_path / "project"
    project_dir.mkdir()
    monkeypatch.chdir(project_dir)
    path = (project_dir if project else isolated_home) / ".claude" / "settings.json"
    path.parent.mkdir()
    path.write_text(json.dumps({"hooks": {"PreToolUse": [{"hooks": [
        {"type": "command", "command": "/gone/kyvvu-claude-hook PreToolUse"},
    ]}]}}), encoding="utf-8")

    assert plugin.doctor()["status"] == "warn"
