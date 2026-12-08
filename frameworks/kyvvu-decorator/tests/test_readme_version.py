"""Keep decorator integration versions named in the README aligned with the package."""

import re
from pathlib import Path

import pytest

from kyvvu import __version__


_README = Path(__file__).resolve().parents[1] / "README.md"
_VERSION = re.compile(r"(?<![\w.])\d+\.\d+\.\d+(?![\w.])")


def _assert_readme_versions_match(readme: str) -> None:
    # The AAG grammar version is independent of the decorator integration package version.
    readme = re.sub(r'`aag_version: "[^"]+"`', "", readme)
    versions = _VERSION.findall(readme)
    assert all(version == __version__ for version in versions), (
        f"README names decorator integration version(s) {versions}, but kyvvu.__version__ is {__version__}"
    )


def test_readme_versions_match_sdk() -> None:
    _assert_readme_versions_match(_README.read_text(encoding="utf-8"))


def test_readme_version_check_rejects_stale_version() -> None:
    wrong_version = "999.999.999" if __version__ != "999.999.999" else "0.0.0"
    with pytest.raises(AssertionError):
        _assert_readme_versions_match(f"decorator integration version {wrong_version}")
