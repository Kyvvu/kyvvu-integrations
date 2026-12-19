"""The CrewAI adapter builds independently and resolves in the shared workspace."""

from __future__ import annotations

import os

import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from zipfile import ZipFile

import yaml
from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import Version


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "frameworks/kyvvu-crewai"


def _project(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding="utf-8"))


def _requirement(project: dict, name: str) -> Requirement:
    matches = [
        Requirement(value)
        for value in project["project"]["dependencies"]
        if Requirement(value).name == name
    ]
    assert len(matches) == 1, f"expected one {name} dependency"
    return matches[0]


def _make_dry_run(target: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed make target names
        ["make", "-n", target],  # noqa: S607 - use the repository's make
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def test_crewai_distribution_uses_the_shared_workspace_and_sources() -> None:
    project = _project(PROJECT / "pyproject.toml")
    workspace = _project(ROOT / "pyproject.toml")["tool"]["uv"]["workspace"]

    assert project["project"]["name"] == "kyvvu-crewai"
    assert "frameworks/*" in workspace["members"]
    assert (ROOT / "uv.lock").is_file()
    assert not (PROJECT / "uv.lock").exists()
    assert project["tool"]["uv"]["sources"]["kyvvu"] == {"workspace": True}
    assert "kyvvu-engine" in _project(ROOT / "pyproject.toml")["tool"]["uv"]["sources"]


def test_crewai_distribution_declares_the_tested_framework_and_sdk_ranges() -> None:
    project = _project(PROJECT / "pyproject.toml")
    python = SpecifierSet(project["project"]["requires-python"])
    crewai = _requirement(project, "crewai")
    kyvvu = _requirement(project, "kyvvu")
    sdk_version = Version(
        re.search(
            r"(?m)^SDK_VERSION=([^\s#]+)",
            (ROOT / "VERSIONS").read_text(encoding="utf-8"),
        ).group(1)
    )
    # From 1.0 the adapter follows the decorator integration major, not one 0.x minor.
    next_sdk_major = Version(f"{sdk_version.major + 1}.0.0")

    assert Version("3.10") not in python
    assert Version("3.11") in python
    assert Version("3.13") in python
    assert Version("3.14") not in python
    assert Version("1.15.21") in crewai.specifier
    assert Version("1.15.20") not in crewai.specifier
    assert Version("2.0.0") not in crewai.specifier
    assert sdk_version in kyvvu.specifier
    assert next_sdk_major not in kyvvu.specifier


def test_lock_targets_check_the_shared_lockfile() -> None:
    for target in ("lock", "lock-check"):
        assert any(
            "uv lock" in line
            and ("--check" in line) == (target == "lock-check")
            for line in _make_dry_run(target).splitlines()
        ), f"make {target} does not run uv lock for kyvvu-crewai"


def test_crewai_environment_contains_the_real_framework_and_listener() -> (
    None
):
    probe = (
        "from importlib.metadata import distribution\n"
        "import crewai\n"
        "from kyvvu_crewai import KyvvuCrewAIListener\n"
        "assert crewai.__file__ is not None\n"
        "assert distribution('kyvvu-crewai').metadata['Name'] == 'kyvvu-crewai'\n"
        "assert KyvvuCrewAIListener.__module__.startswith('kyvvu_crewai')\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed uv command and probe
        [  # noqa: S607 - use the uv executable on PATH
            os.environ.get("UV", "uv"),
            "run",
            "--no-sync",
            "--directory",
            "frameworks/kyvvu-crewai",
            "python",
            "-c",
            probe,
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_built_wheel_contains_a_loadable_listener_and_default_template(
    tmp_path: Path,
) -> None:
    source = tmp_path / "source"
    shutil.copytree(
        PROJECT,
        source,
        ignore=shutil.ignore_patterns(
            ".venv", ".pytest_cache", "__pycache__", "*.egg-info", "dist"
        ),
    )
    output = tmp_path / "dist"
    built = subprocess.run(  # noqa: S603 - fixed uv build command
        [  # noqa: S607 - use the uv executable on PATH
            os.environ.get("UV", "uv"),
            "build",
            "--wheel",
            "-o",
            str(output),
        ],
        cwd=source,
        capture_output=True,
        text=True,
    )
    assert built.returncode == 0, built.stderr
    wheels = list(output.glob("kyvvu_crewai-*.whl"))
    assert len(wheels) == 1, "the project must build one kyvvu-crewai wheel"
    wheel = wheels[0]
    with ZipFile(wheel) as archive:
        assert "kyvvu_crewai/py.typed" in archive.namelist()
        assert any(
            name.startswith("kyvvu_crewai/") and name.endswith("crewai.template.yaml")
            for name in archive.namelist()
        ), "the default CrewAI template must be wheel package data"

    probe = (
        "import sys\n"
        "from importlib import resources\n"
        "sys.path.insert(0, sys.argv[1])\n"
        "from kyvvu_crewai import KyvvuCrewAIListener\n"
        "from kyvvu import Kyvvu\n"
        "from kyvvu_engine import KyvvuSettings\n"
        "assert sys.argv[1] in sys.modules[KyvvuCrewAIListener.__module__].__file__\n"
        "kv = Kyvvu(agent_id='wheel-agent', settings=KyvvuSettings("
        "policies=[], log_location='none', sweep_enabled=False))\n"
        "listener = KyvvuCrewAIListener(kv)\n"
        "template = resources.files(listener.template_package) / "
        "f'{listener.template_name}.template.yaml'\n"
        "assert template.read_text(encoding='utf-8')\n"
    )
    loaded = subprocess.run(  # noqa: S603 - fixed interpreter and wheel probe
        [sys.executable, "-c", probe, str(wheel)],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert loaded.returncode == 0, loaded.stderr


def test_dependabot_updates_the_workspace_lockfile() -> None:
    config = yaml.safe_load(
        (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
    )
    entries = [
        entry
        for entry in config["updates"]
        if entry.get("package-ecosystem") == "uv"
        and entry.get("directory") == "/"
    ]
    assert len(entries) == 1



def test_standard_test_commands_run_crewai_from_its_own_project() -> None:
    assert "scripts/test-packages.py" in _make_dry_run("test")
    assert "--directory frameworks/kyvvu-crewai pytest tests/" in _make_dry_run("test-crewai")
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()
    assert "scripts/check-packages.py" in workflow
