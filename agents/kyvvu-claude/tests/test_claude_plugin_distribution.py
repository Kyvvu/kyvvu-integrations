"""The Claude package installs as a ``kyvvu`` CLI plugin."""

from __future__ import annotations

import tomllib
from pathlib import Path


PACKAGE_ROOT = Path(__file__).resolve().parents[1]


def _project_metadata() -> dict[str, object]:
    return tomllib.loads((PACKAGE_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def test_claude_distribution_registers_a_kyvvu_command() -> None:
    project = _project_metadata()
    entry_points = project.get("entry-points", {})

    assert entry_points.get("kyvvu.cli_plugins", {}).get("claude")


def test_claude_distribution_has_standalone_console_command() -> None:
    project = _project_metadata()

    assert project.get("scripts", {}).get("kyvvu-claude") == "kyvvu_claude.cli:app"


def test_changelog_names_the_new_claude_commands() -> None:
    changelog = (PACKAGE_ROOT / "CHANGELOG.md").read_text(encoding="utf-8")

    for command in (
        "kyvvu claude setup", "kyvvu claude status", "kyvvu claude refresh",
        "kyvvu claude set", "kyvvu claude hooks install", "kyvvu claude hooks remove",
    ):
        assert command in changelog
