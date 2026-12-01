"""The extracted package names its install command when CrewAI is missing."""

from __future__ import annotations

import ast
import re
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "frameworks/kyvvu-crewai"


def _install_hint() -> str:
    source = (PROJECT / "kyvvu_crewai/crewai.py").read_text(encoding="utf-8")
    messages = [
        ast.literal_eval(node.exc.args[0])
        for node in ast.walk(ast.parse(source))
        if isinstance(node, ast.Raise)
        and isinstance(node.exc, ast.Call)
        and isinstance(node.exc.func, ast.Name)
        and node.exc.func.id == "ImportError"
    ]
    assert len(messages) == 1
    return messages[0]


def test_missing_crewai_hint_installs_the_extracted_distribution() -> None:
    assert "pip install kyvvu-crewai" in _install_hint()


def test_locked_crewai_is_within_the_declared_tested_range() -> None:
    project = tomllib.loads((PROJECT / "pyproject.toml").read_text(encoding="utf-8"))
    requirement = next(
        Requirement(value) for value in project["project"]["dependencies"]
        if Requirement(value).name == "crewai"
    )
    lock = (ROOT / "uv.lock").read_text(encoding="utf-8")
    locked = re.search(r'name = "crewai"\nversion = "([^"]+)"', lock)
    assert locked is not None
    assert Version(locked.group(1)) in requirement.specifier
