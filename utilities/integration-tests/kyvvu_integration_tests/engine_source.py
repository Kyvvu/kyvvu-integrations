"""Locate conformance evidence in the exact pinned engine source, never a floating checkout."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import shutil
import tomllib


DEFAULT_CACHE = Path(os.environ.get("UV_CACHE_DIR", str(Path.home() / ".cache/uv")))


def engine_source(root: Path) -> Path:
    pin = tomllib.loads((root / "pyproject.toml").read_text())["tool"]["uv"]["sources"]["kyvvu-engine"]["rev"]
    explicit = os.environ.get("KYVVU_ENGINE_SOURCE")
    cache = Path(os.environ.get("UV_CACHE_DIR", str(DEFAULT_CACHE)))
    candidates = [Path(explicit)] if explicit else sorted((cache / "git-v0/checkouts").glob("*/*"))
    git = shutil.which("git")
    if git is None:
        raise FileNotFoundError("git is required to verify the engine source pin")
    for path in candidates:
        if not (path / "conformance/policies").is_dir():
            continue
        head = subprocess.run(  # noqa: S603 - read-only git command in a source candidate
            [git, "-C", str(path), "rev-parse", "HEAD"], capture_output=True, text=True, check=False,
        )
        if head.returncode == 0 and head.stdout.strip() == pin:
            clean = subprocess.run(  # noqa: S603 - read-only comparison with the pinned tree
                [git, "-C", str(path), "diff", "--quiet", "HEAD", "--", "conformance"], check=False,
            )
            untracked = subprocess.run(  # noqa: S603 - read-only listing of conformance additions
                [git, "-C", str(path), "ls-files", "--others", "--exclude-standard", "--", "conformance"],
                capture_output=True, text=True, check=False,
            )
            if clean.returncode or untracked.returncode or untracked.stdout.strip():
                raise ValueError(f"step 4: pinned engine conformance source is modified: {path}")
            return path
    raise ValueError(f"step 4: pinned engine source {pin} unavailable; sync with uv or set KYVVU_ENGINE_SOURCE")


def cases(root: Path) -> list[Path]:
    paths = sorted((engine_source(root) / "conformance/policies").rglob("*.yaml"))
    if not paths:
        raise ValueError("step 4: pinned engine has no policy conformance cases")
    return paths
