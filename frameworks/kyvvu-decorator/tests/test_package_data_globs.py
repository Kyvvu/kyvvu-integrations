# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Tests that every shipped data file is covered by a package-data glob (#442).

``[tool.setuptools.package-data]`` globs are per-package and do **not**
recurse, which produces two silent failure modes:

- A data file no glob matches is simply absent from the wheel. Nothing warns.
  ``kyvvu/templates/patterns/*.pattern.yaml`` sat in that state -- the
  declared ``templates/*.yaml`` does not reach a subdirectory -- and it was
  latent only because nothing loaded the pattern files yet.
- A glob that matches nothing is dead configuration that reads as a promise.
  ``kyvvu_engine = ["templates/*.yaml"]`` claimed the engine shipped template
  YAML; it never did.

These tests run against the source checkout, which is where the globs can be
compared with the files they are supposed to cover. Building the wheel and
listing its contents is the end-to-end check; this is the one that fails in CI
on the commit that introduces the drift.
"""
from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Dict, List

import pytest

# Suffixes that are data, not code: if a file with one of these lands inside a
# package directory, it is there to be read at runtime and must reach the
# wheel. ``.md`` and ``.txt`` are deliberately absent -- READMEs next to data
# files are documentation for the repository, not payload.
_DATA_SUFFIXES = frozenset({".yaml", ".yml", ".json", ".tmpl"})

# The distributions this checks, as (pyproject path, top-level package dir).
_ROOT = Path(__file__).resolve().parents[3]
_DISTRIBUTIONS = tuple(
    (str(project.relative_to(_ROOT)), str((project.parent / module).relative_to(_ROOT)))
    for project in sorted(_ROOT.glob("*/*/pyproject.toml"))
    for module in tomllib.loads(project.read_text()).get("tool", {}).get("setuptools", {}).get(
        "packages", {}).get("find", {}).get("include", [])[:1]
)



def _repo_root() -> Path | None:
    """Return the repository root, or ``None`` outside a source checkout."""
    for candidate in Path(__file__).resolve().parents:
        if (candidate / "frameworks/kyvvu-decorator" / "pyproject.toml").is_file():
            return candidate
    return None


def _package_dir(root: Path, package: str) -> Path:
    """Resolve a package-data key to its directory.

    Keys are dotted package names (``kyvvu``, ``kyvvu.baseline``) relative to
    the distribution's top-level package directory.

    Args:
        root: The distribution's top-level package directory.
        package: The dotted package name used as the package-data key.

    Returns:
        The directory the key's globs are relative to.
    """
    parts = package.split(".")
    return root.joinpath(*parts[1:]) if len(parts) > 1 else root


def _declared_globs(pyproject: Path) -> Dict[str, List[str]]:
    """Return the ``[tool.setuptools.package-data]`` table, or an empty one."""
    data: Dict[str, Any] = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    tool: Dict[str, Any] = data.get("tool", {}).get("setuptools", {})
    table: Dict[str, List[str]] = tool.get("package-data", {})
    return table


@pytest.mark.parametrize("pyproject_rel,package_rel", _DISTRIBUTIONS)
def test_every_data_file_is_matched_by_a_glob(
    pyproject_rel: str, package_rel: str
) -> None:
    """No data file inside a package is left out of the wheel.

    Fails on ``origin/main``: the four ``kyvvu/templates/patterns/`` pattern
    files match no declared glob there.
    """
    root = _repo_root()
    if root is None:  # pragma: no cover - only outside a checkout
        pytest.skip("no source checkout")
    pyproject = root / pyproject_rel
    package_dir = root / package_rel
    if not pyproject.is_file() or not package_dir.is_dir():  # pragma: no cover
        pytest.skip(f"{pyproject_rel} not present")

    globs = _declared_globs(pyproject)
    matched: set[Path] = set()
    for package, patterns in globs.items():
        base = _package_dir(package_dir, package)
        for pattern in patterns:
            matched.update(path.resolve() for path in base.glob(pattern))

    data_files = {
        path.resolve()
        for path in package_dir.rglob("*")
        if path.is_file()
        and path.suffix in _DATA_SUFFIXES
        and "__pycache__" not in path.parts
    }
    missing = sorted(str(path.relative_to(root)) for path in data_files - matched)

    assert not missing, (
        "these data files are inside a package but no package-data glob "
        f"matches them, so they are absent from the {pyproject_rel} wheel: "
        f"{missing}"
    )


@pytest.mark.parametrize("pyproject_rel,package_rel", _DISTRIBUTIONS)
def test_no_declared_glob_matches_nothing(pyproject_rel: str, package_rel: str) -> None:
    """Every declared glob covers at least one real file.

    Fails on ``origin/main``: ``kyvvu_engine = ["templates/*.yaml"]`` matches
    nothing there.
    """
    root = _repo_root()
    if root is None:  # pragma: no cover - only outside a checkout
        pytest.skip("no source checkout")
    pyproject = root / pyproject_rel
    package_dir = root / package_rel
    if not pyproject.is_file() or not package_dir.is_dir():  # pragma: no cover
        pytest.skip(f"{pyproject_rel} not present")

    stale: List[str] = []
    for package, patterns in _declared_globs(pyproject).items():
        base = _package_dir(package_dir, package)
        for pattern in patterns:
            if not any(base.glob(pattern)):
                stale.append(f"{package} = {pattern!r}")

    assert not stale, (
        f"these {pyproject_rel} package-data globs match no file -- remove "
        f"them or fix them: {stale}"
    )


def test_the_template_system_still_ships_no_template_yaml() -> None:
    """Records *why* the engine's package-data glob was removed.

    The template system lives in ``kyvvu_templates/``, the kyvvu-templates
    distribution (#940); the template YAML files live with their integrations.
    If that ever changes, this fails and a glob has to come back.
    """
    root = _repo_root()
    if root is None:  # pragma: no cover - only outside a checkout
        pytest.skip("no source checkout")

    templates = root / "shared/kyvvu-templates/kyvvu_templates"
    assert templates.is_dir()
    assert sorted(path.name for path in templates.glob("*.yaml")) == []


def test_integration_examples_are_declared() -> None:
    root = _repo_root()
    assert root is not None
    for project, module in (
        ("frameworks/kyvvu-decorator", "kyvvu"),
        ("agents/kyvvu-claude", "kyvvu_claude"),
        ("agents/kyvvu-acs", "kyvvu_acs"),
    ):
        assert "manifests/*.yaml" in _declared_globs(root / project / "pyproject.toml")[module]
