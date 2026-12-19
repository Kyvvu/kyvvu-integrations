"""VERSIONS is the release roster: a workspace package is on PyPI only at the version it records."""
from __future__ import annotations

from pathlib import Path

REPOSITORY = "https://github.com/Kyvvu/kyvvu-integrations.git"


def roster_key(distribution: str) -> str:
    if distribution == "kyvvu":
        return "SDK_VERSION"
    return distribution.removeprefix("kyvvu-").upper().replace("-", "_") + "_VERSION"


def released_version(root: Path, distribution: str) -> str | None:
    """Return the version on PyPI, or None for a package that has not been released."""
    lines = (root / "VERSIONS").read_text().splitlines()
    versions = dict(line.split("=", 1) for line in lines if line and not line.startswith("#"))
    return versions.get(roster_key(distribution))


def install_requirement(package: Path, distribution: str) -> str:
    """The requirement docs give: the PyPI release, or the source tree when there is none."""
    root = package.parents[1]
    version = released_version(root, distribution)
    if version is not None:
        return f"{distribution}=={version}"
    return f"{distribution} @ git+{REPOSITORY}#subdirectory={package.relative_to(root).as_posix()}"
