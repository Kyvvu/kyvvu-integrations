"""Choose and install the authoritative PyPI baseline before each package run."""
from __future__ import annotations

from functools import lru_cache
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
from typing import Any
from urllib.error import HTTPError
from urllib.request import urlopen

from packaging.requirements import Requirement
from packaging.version import Version


@lru_cache(maxsize=1)
def pypi_releases() -> dict[str, list[dict[str, Any]]]:
    try:
        with urlopen("https://pypi.org/pypi/kyvvu-engine/json", timeout=30) as response:  # noqa: S310 - fixed HTTPS PyPI URL
            data: dict[str, list[dict[str, Any]]] = json.load(response)["releases"]
            return data
    except HTTPError as error:
        if error.code == 404:
            return {}
        raise


def select_release(requirement: str, releases: dict[str, list[dict[str, Any]]]) -> str | None:
    specifier = Requirement(requirement).specifier
    candidates = [Version(value) for value, files in releases.items()
                  if files and any(not item.get("yanked", False) for item in files)
                  and not Version(value).is_prerelease and not Version(value).is_devrelease
                  and Version(value) in specifier]
    return str(max(candidates)) if candidates else None


def engine_requirement(root: Path, package: Path) -> Requirement:
    """Include the engine constraints inherited through workspace integrations."""
    projects = [tomllib.loads(path.read_text())["project"] for path in root.glob("*/*/pyproject.toml")]
    dependencies = {project["name"]: project.get("dependencies", []) for project in projects}
    pending = list(tomllib.loads((package / "pyproject.toml").read_text())["project"]["dependencies"])
    visited: set[str] = set()
    engines: list[Requirement] = []
    while pending:
        requirement = Requirement(pending.pop())
        if requirement.marker and not requirement.marker.evaluate():
            continue
        if requirement.name == "kyvvu-engine":
            engines.append(requirement)
        elif requirement.name not in visited:
            visited.add(requirement.name)
            pending.extend(dependencies.get(requirement.name, []))
    if not engines:
        raise ValueError(f"{package}: no engine requirement found")
    extras = sorted({extra for requirement in engines for extra in requirement.extras})
    suffix = "[" + ",".join(extras) + "]" if extras else ""
    return Requirement("kyvvu-engine" + suffix + ",".join(str(item.specifier) for item in engines))


def install_baseline(root: Path, package: Path) -> str:
    requirement = engine_requirement(root, package)
    release = select_release(str(requirement), pypi_releases())
    extras = "[" + ",".join(sorted(requirement.extras)) + "]" if requirement.extras else ""
    if release:
        target = f"kyvvu-engine{extras}=={release}"
        label = release
    else:
        pin = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"]["sources"]["kyvvu-engine"]
        target = f"kyvvu-engine{extras} @ git+{pin['git']}@{pin['rev']}#subdirectory={pin['subdirectory']}"
        label = f"{pin['rev']} (unreleased)"
    subprocess.run(  # noqa: S603 - fixed uv argv and validated package requirement
        [os.environ.get("UV", "uv"), "pip", "install", "--python", sys.executable,
         "--default-index", "https://pypi.org/simple", "--reinstall-package", "kyvvu-engine", target],
        check=True,
    )
    return label
