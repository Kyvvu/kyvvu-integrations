"""``kyvvu-hermes`` setup, status and uninstall against a Hermes home."""
from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
import yaml
from typer.testing import CliRunner

from kyvvu_hermes import cli, hermes_version, install, plugin_source_path
from kyvvu_hermes.config import Config, load

ORIGINAL = "# my settings\nmodel:\n  default: local-model   # a comment\n"


@pytest.fixture
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    for key in list(os.environ):
        if key.startswith(("KV_", "HERMES_", "KYVVU_")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("KYVVU_HERMES_CONFIG_DIR", str(tmp_path / "kyvvu"))
    hermes = tmp_path / "hermes"
    hermes.mkdir()
    (hermes / "config.yaml").write_text(ORIGINAL)
    hermes_on_path(tmp_path, monkeypatch, "Hermes Agent v1.1.2 (2026.9.24)")
    return hermes


def hermes_on_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str) -> None:
    """Put a `hermes` command first on PATH that prints this answer."""
    command = tmp_path / "bin" / "hermes"
    command.parent.mkdir(exist_ok=True)
    command.write_text(f"#!/bin/sh\necho '{answer}'\n")
    command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{command.parent}:/usr/bin:/bin")


def run(*args: str) -> object:
    return CliRunner().invoke(cli.app, list(args))


def test_setup_installs_and_enables_the_plugin(home: Path, tmp_path: Path) -> None:
    result = run("setup", "--local", "--hermes-home", str(home))
    assert result.exit_code == 0, result.output
    for name in ("__init__.py", "plugin.yaml"):
        assert (home / "plugins/kyvvu" / name).read_bytes() == (plugin_source_path() / name).read_bytes()
    document = yaml.safe_load((home / "config.yaml").read_text())
    assert document["plugins"]["enabled"] == ["kyvvu"] and document["model"] == {"default": "local-model"}
    settings = json.loads((tmp_path / "kyvvu/plugin/plugin.json").read_text())
    assert settings["serve_command"] == [sys.executable, "-m", "kyvvu_hermes", "serve"]
    assert "api_key" not in settings


def test_setup_keeps_other_enabled_plugins(home: Path) -> None:
    (home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["other"], "disabled": ["kyvvu"]}}))
    run("setup", "--local", "--hermes-home", str(home))
    plugins = yaml.safe_load((home / "config.yaml").read_text())["plugins"]
    assert plugins == {"enabled": ["other", "kyvvu"], "disabled": []}


def test_second_setup_changes_nothing(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    paths = [path for path in (tmp_path / "kyvvu").rglob("*") if path.is_file()]
    paths += [home / "config.yaml", home / "plugins/kyvvu/__init__.py"]
    before = {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths}
    second = run("setup", "--local", "--hermes-home", str(home))
    assert "nothing changed" in second.output
    assert {path: (path.read_bytes(), path.stat().st_mtime_ns) for path in paths} == before


def test_files_are_private_and_in_the_integration_directory(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    directory = tmp_path / "kyvvu"
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700
    for name in ("plugin", "run"):
        assert stat.S_IMODE((directory / name).stat().st_mode) == 0o700, name
    assert sorted(path.name for path in (directory / "plugin").iterdir()) == ["plugin.json", "serve.token"]
    for name in ("config.json", "plugin/plugin.json", "plugin/serve.token", "install.json"):
        assert stat.S_IMODE((directory / name).stat().st_mode) == 0o600, name


def test_integration_never_reads_the_cli_configuration() -> None:
    package = Path(cli.__file__).parent
    for path in package.rglob("*.py"):
        text = path.read_text()
        assert "config.toml" not in text and "kyvvu_cli" not in text, path.name


def test_uninstall_restores_config_byte_for_byte(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    result = run("uninstall")
    assert result.exit_code == 0, result.output
    assert (home / "config.yaml").read_text() == ORIGINAL
    assert not (home / "plugins/kyvvu").exists()
    assert sorted(path.name for path in (tmp_path / "kyvvu").iterdir()) == ["config.json"]
    assert "Nothing to remove" in run("uninstall").output


def test_uninstall_after_other_changes_removes_only_its_entry(home: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    document = yaml.safe_load((home / "config.yaml").read_text())
    document["plugins"]["enabled"].append("other")
    document["display"] = {"compact": True}
    (home / "config.yaml").write_text(yaml.safe_dump(document))
    run("uninstall")
    after = yaml.safe_load((home / "config.yaml").read_text())
    assert after["plugins"]["enabled"] == ["other"] and after["display"] == {"compact": True}


def test_uninstall_removes_a_config_file_setup_created(home: Path) -> None:
    (home / "config.yaml").unlink()
    run("setup", "--local", "--hermes-home", str(home))
    assert (home / "config.yaml").exists()
    run("uninstall")
    assert not (home / "config.yaml").exists()


def test_uninstall_keeps_the_log_until_purge(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    log = tmp_path / "kyvvu/run/serve.log"
    log.write_text("line\n")
    run("uninstall")
    assert log.read_text() == "line\n"
    run("uninstall", "--purge")
    assert not (tmp_path / "kyvvu").exists()


def test_purge_deletes_the_configuration(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    run("uninstall", "--purge")
    assert not (tmp_path / "kyvvu").exists()


def test_setup_without_a_hermes_home_fails_clearly(home: Path, tmp_path: Path) -> None:
    result = run("setup", "--local", "--hermes-home", str(tmp_path / "absent"))
    assert result.exit_code == 1 and "no Hermes home" in result.output


def test_setup_without_a_key_names_kyvvu_connect(home: Path) -> None:
    result = run("setup", "--hermes-home", str(home))
    assert result.exit_code == 1 and "kyvvu connect" in result.output and "--local" in result.output


def test_setup_reads_the_key_from_the_environment_and_registers(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("KV_API_KEY", "platform-key")
    with patch("kyvvu_hermes.agent.register_agent", return_value="agent_123") as register:
        result = run("setup", "--hermes-home", str(home), "--agent-key", "my-hermes")
    assert result.exit_code == 0, result.output
    assert register.call_args.args[0].agent_key == "my-hermes"
    saved = load()
    assert (saved.api_key, saved.agent_id, saved.local) == ("platform-key", "agent_123", False)
    assert "Assign manifests" in result.output


def test_local_setup_after_platform_setup_clears_the_key(home: Path) -> None:
    with patch("kyvvu_hermes.agent.register_agent", return_value="agent_123"):
        run("setup", "--api-key", "platform-key", "--hermes-home", str(home))
    run("setup", "--local")
    assert load().api_key == "" and load().agent_id is None


def test_status_reports_the_install(home: Path) -> None:
    assert run("status").exit_code == 1
    run("setup", "--local", "--hermes-home", str(home), "--monitor")
    status = run("status")
    assert status.exit_code == 0 and "installed, enabled" in status.output and "monitor" in status.output
    (home / "plugins/kyvvu/__init__.py").write_text("# changed\n")
    assert run("status").exit_code == 1


@pytest.mark.parametrize(("answer", "shown", "warned"), [
    ("Hermes Agent v1.0.7 (x)", "1.0.7", ""), ("Hermes Agent v1.1.9 (x)", "1.1.9", ""),
    ("Hermes Agent v1.0.6 (x)", "1.0.6", "not tested with Hermes Agent 1.0.6"),
    ("Hermes Agent v0.19.0 (x)", "0.19.0", "not tested with Hermes Agent 0.19.0"),
    ("Hermes Agent v1.2.0 (x)", "1.2.0", "not tested with Hermes Agent 1.2.0"),
    ("something else", "unknown version", "could not read the version of Hermes"),
])
def test_setup_and_status_warn_about_an_unsupported_hermes(
    home: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, answer: str, shown: str, warned: str,
) -> None:
    hermes_on_path(tmp_path, monkeypatch, answer)
    for result in (run("setup", "--local", "--hermes-home", str(home)), run("status")):
        assert result.exit_code == 0
        assert warned in result.output
        assert ("WARNING" in result.output) == bool(warned)
    assert f"Hermes:       {shown}," in run("status").output


def test_a_missing_hermes_command_gives_a_warning(home: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/nonexistent")
    result = run("setup", "--local", "--hermes-home", str(home))
    assert result.exit_code == 0 and "could not read the version of Hermes" in result.output


def test_the_supported_range_is_the_one_of_the_integration() -> None:
    declared = yaml.safe_load((Path(__file__).parents[1] / "integration.yaml").read_text())["supported_versions"]
    low, high = (".".join(map(str, version)).removesuffix(".0") for version in hermes_version.SUPPORTED)
    assert declared == {"hermes-agent": f">={low},<{high}"}


def test_repeated_setup_keeps_the_mode_and_applies_an_edited_configuration(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home))
    path = tmp_path / "kyvvu/config.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "fail_mode": "closed"}))
    with patch("kyvvu_hermes.serve_process.outdated", return_value=True), \
            patch("kyvvu_hermes.serve_process.stop", return_value=True) as stop:
        result = run("setup")
    assert result.exit_code == 0 and "Local mode" in result.output and stop.called
    assert json.loads((tmp_path / "kyvvu/plugin/plugin.json").read_text())["fail_mode"] == "closed"


def test_setup_refuses_windows(home: Path) -> None:
    with patch("kyvvu_hermes.cli.sys.platform", "win32"):
        result = run("setup", "--local", "--hermes-home", str(home))
    assert result.exit_code == 1 and "not on Windows" in result.output
    assert not (home / "plugins").exists()


def test_external_sidecar_is_saved_and_reported(home: Path, tmp_path: Path) -> None:
    run("setup", "--local", "--hermes-home", str(home), "--external-sidecar")
    settings = json.loads((tmp_path / "kyvvu/plugin/plugin.json").read_text())
    assert load().external_sidecar and settings["external_sidecar"]
    assert "started separately, socket" in run("status").output
    assert "nothing changed" in run("setup", "--local").output
    run("setup", "--local", "--managed-sidecar")
    assert not load().external_sidecar


def test_console_script_and_module_entry_point(home: Path) -> None:
    script = Path(sys.executable).with_name("kyvvu-hermes")
    assert "setup" in subprocess.run([str(script), "--help"], capture_output=True, text=True, check=True).stdout
    module = [sys.executable, "-m", "kyvvu_hermes", "--help"]
    assert "uninstall" in subprocess.run(module, capture_output=True, text=True, check=True).stdout


def test_existing_foreign_directory_is_not_overwritten(home: Path) -> None:
    (home / "plugins/kyvvu").mkdir(parents=True)
    (home / "plugins/kyvvu/notes.txt").write_text("mine")
    with pytest.raises(install.InstallError):
        install.install(home, home / "record.json")


def test_default_agent_key_is_stable() -> None:
    assert Config().agent_key == Config().agent_key and Config().agent_key.startswith("hermes-")


@pytest.mark.parametrize("foreign", [True, False])
def test_setup_and_status_warn_about_a_hermes_home_of_another_user(
    foreign: bool, home: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`docker exec` as root: Hermes runs as another user and cannot read root's settings."""
    owner = home.stat().st_uid
    monkeypatch.setattr(os, "getuid", lambda: owner + 1 if foreign else owner)
    for result in (run("setup", "--local", "--hermes-home", str(home)), run("status")):
        assert result.exit_code == 0, result.output
        assert ("blocks every tool call" in result.output) == foreign, result.output
