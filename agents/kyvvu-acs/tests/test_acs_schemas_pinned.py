"""The vendored ACS schemas agree, byte for byte, with pin.json.

Mirrors the AAG conformance pinning: every vendored file's sha256 must equal the
digest recorded in ``pin.json`` and vice versa, so a hand-edit of a schema or a
drift between the files and the pin is a failing test rather than a silent
divergence from the pinned upstream commit. Each schema must also still parse as
JSON.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

SCHEMAS = Path(__file__).resolve().parent.parent / "kyvvu_acs" / "acs" / "schema_data"
PIN = SCHEMAS / "pin.json"


def _pin() -> dict[str, object]:
    return json.loads(PIN.read_text())  # type: ignore[no-any-return]


def _vendored_files() -> list[Path]:
    """Every file under schema_data/ except pin.json itself."""
    return sorted(path for path in SCHEMAS.rglob("*") if path.is_file() and path != PIN)


def _relative(path: Path) -> str:
    return path.relative_to(SCHEMAS).as_posix()


def test_pin_metadata() -> None:
    """pin.json carries the fields the refresh script writes."""
    pin = _pin()
    assert pin["repo"] == "https://github.com/GenAI-Security-Project/agent-control-standard"
    assert pin["commit"] == "834f3f0d51e7bbbd9a68ff682bec89f97ddd72d8"
    assert pin["version"] == "0.1.4"
    assert isinstance(pin["refresh_command"], str) and pin["refresh_command"]
    assert isinstance(pin["sha256"], dict) and pin["sha256"]


def test_every_vendored_file_matches_pin() -> None:
    """Each vendored file hashes to the digest pin.json records for it."""
    sha256 = _pin()["sha256"]
    assert isinstance(sha256, dict)
    for path in _vendored_files():
        relative = _relative(path)
        assert relative in sha256, f"{relative} is vendored but has no pin.json entry"
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert digest == sha256[relative], f"{relative} does not match its pinned sha256"


def test_every_pin_entry_has_a_file() -> None:
    """Each pin.json entry names a file that exists on disk."""
    sha256 = _pin()["sha256"]
    assert isinstance(sha256, dict)
    present = {_relative(path) for path in _vendored_files()}
    for relative in sha256:
        assert relative in present, f"pin.json names {relative} but no such file is vendored"


def test_pin_and_files_are_the_same_set() -> None:
    """The vendored set and the pinned set are exactly equal (bidirectional)."""
    sha256 = _pin()["sha256"]
    assert isinstance(sha256, dict)
    assert {_relative(path) for path in _vendored_files()} == set(sha256)


@pytest.mark.parametrize("path", _vendored_files(), ids=_relative)
def test_each_schema_parses_as_json(path: Path) -> None:
    """Every vendored ``.json`` file parses as JSON."""
    assert path.suffix == ".json", f"unexpected non-JSON vendored file: {_relative(path)}"
    json.loads(path.read_text())
