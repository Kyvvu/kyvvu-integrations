"""Discover package identities from workspace metadata, without a second inventory."""

from pathlib import Path

import tomllib


def project_name(path: Path) -> str:
    return tomllib.loads(path.read_text())["project"]["name"]


def integration_names(root: Path) -> set[str]:
    return {
        project_name(manifest.parent / "pyproject.toml")
        for folder in ("frameworks", "harnesses")
        for manifest in (root / folder).glob("*/integration.yaml")
    }


def shared_names(root: Path) -> set[str]:
    return {project_name(path) for path in (root / "shared").glob("*/pyproject.toml")}
