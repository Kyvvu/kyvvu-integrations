"""Build a package wheel in an isolated source directory."""

import os
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

def _versions() -> dict[str, str]:
    return {
        key: value.split("#", 1)[0].strip()
        for line in (ROOT / "VERSIONS").read_text(encoding="utf-8").splitlines()
        if "=" in line and not line.lstrip().startswith("#")
        for key, value in [line.split("=", 1)]
    }


def _run(command: list[str], cwd: Path, *, environment: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        command, cwd=cwd, env=environment, capture_output=True, text=True, check=False, timeout=180,
    )


def _build_wheel(project: str, module: str, directory: Path) -> Path:
    original = ROOT / project
    assert (original / "pyproject.toml").is_file(), f"{project} must be a buildable distribution"
    assert (original / module / "__init__.py").is_file(), f"{project} must ship {module}"

    source = directory / "sources" / project
    source.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        original, source,
        ignore=shutil.ignore_patterns(
            "tests", "build", "dist", "*.egg-info", "__pycache__", "*.pyc", ".venv",
            ".pytest_cache", ".mypy_cache", ".ruff_cache",
        ),
    )
    (source / module / "_build_info.json").write_text(
        json.dumps({"commit": "0" * 40, "versions": _versions()}), encoding="utf-8",
    )
    wheels = directory / "wheels"
    wheels.mkdir(exist_ok=True)
    built = _run([os.environ.get("UV", "uv"), "build", "--wheel", "--out-dir", str(wheels), str(source)], directory)
    assert built.returncode == 0, built.stdout + built.stderr
    matches = list(wheels.glob(f"{module}-*.whl"))
    assert len(matches) == 1, f"expected one {project} wheel, found {matches}"
    return matches[0]

