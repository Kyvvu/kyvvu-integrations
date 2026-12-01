"""Refresh the vendored OWASP ACS JSON schemas from a reviewed Git commit.

Mirrors ``scripts/update-aag-fixtures.py``: it re-downloads every file under
``specification/v0.1.0/`` of the Agent Control Standard at a pinned commit,
rewrites the vendored copies under ``kyvvu-acs/kyvvu_acs/acs/schema_data/`` preserving the
upstream relative layout, and rewrites ``pin.json`` (the ``commit``, ``version``
and the per-file ``sha256`` map).

The AAG updater reads a local ``git`` checkout; ACS has no such sibling
convention in this repo, so this one fetches from GitHub: it lists the tree at
the commit (so every file is found, not a hand-maintained list) and downloads
each blob verbatim from ``raw.githubusercontent.com``. Pass ``--commit`` to pin a
new commit; it defaults to the one already in ``pin.json``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = ROOT / "kyvvu_acs" / "acs" / "schema_data"
PIN = SCHEMAS / "pin.json"
SOURCE_REPO = "https://github.com/GenAI-Security-Project/agent-control-standard"
OWNER_REPO = "GenAI-Security-Project/agent-control-standard"
# Everything below this prefix is vendored; the vendored layout drops it.
SPEC_PREFIX = "specification/v0.1.0/"


def _fetch(url: str) -> bytes:
    # url is always a hardcoded https://api.github.com or
    # https://raw.githubusercontent.com address built from OWNER_REPO and a
    # validated commit SHA, never user input.
    if not url.startswith("https://"):
        raise ValueError(f"refusing non-https fetch: {url}")
    with urllib.request.urlopen(url) as response:
        data: bytes = response.read()
    return data


def list_files(commit: str) -> list[str]:
    """Return every blob path under ``specification/v0.1.0/`` at ``commit``."""
    url = f"https://api.github.com/repos/{OWNER_REPO}/git/trees/{commit}?recursive=1"
    tree = json.loads(_fetch(url).decode("utf-8"))
    if tree.get("truncated"):
        raise RuntimeError("GitHub truncated the tree listing; cannot vendor reliably")
    paths = [
        node["path"]
        for node in tree["tree"]
        if node["type"] == "blob" and node["path"].startswith(SPEC_PREFIX)
    ]
    if not paths:
        raise RuntimeError(f"no files under {SPEC_PREFIX} at {commit}")
    return sorted(paths)


def source_file(commit: str, path: str) -> bytes:
    """Download one blob verbatim from raw.githubusercontent.com."""
    url = f"https://raw.githubusercontent.com/{OWNER_REPO}/{commit}/{path}"
    return _fetch(url)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", help="reviewed full ACS commit SHA (default: pin.json's)")
    parser.add_argument(
        "--version",
        help="release version label for pin.json (default: pin.json's)",
    )
    args = parser.parse_args()

    current = json.loads(PIN.read_text()) if PIN.exists() else {}
    commit = args.commit or current.get("commit")
    if commit is None:
        parser.error("no --commit given and pin.json has none")
    if not re.fullmatch(r"[0-9a-f]{40}", commit):
        parser.error("--commit must be a full, lower-case 40-character SHA")
    version = args.version or current.get("version")
    if version is None:
        parser.error("no --version given and pin.json has none")

    paths = list_files(commit)
    contents = {path[len(SPEC_PREFIX) :]: source_file(commit, path) for path in paths}

    # Remove any stale vendored files before rewriting, so a renamed or deleted
    # upstream file does not linger with no pin entry.
    for existing in sorted(SCHEMAS.rglob("*")):
        if existing.is_file() and existing != PIN:
            existing.unlink()

    for relative, data in contents.items():
        dest = SCHEMAS / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)

    pin = {
        "repo": SOURCE_REPO,
        "commit": commit,
        "version": version,
        "refresh_command": (
            f"python3 kyvvu-acs/scripts/update-acs-schemas.py --commit {commit} --version {version}"
        ),
        "sha256": {
            relative: hashlib.sha256(data).hexdigest()
            for relative, data in sorted(contents.items())
        },
    }
    PIN.write_text(json.dumps(pin, indent=2) + "\n")


if __name__ == "__main__":
    main()
