"""Shipped examples, experiments and doc snippets use the current action kind."""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
_ACTION_KIND_IMPORT = re.compile(
    r"from (kyvvu|kyvvu\.schemas|kyvvu_engine|kyvvu_engine\.schemas) import \(?[^)\n]*(?:\n[^)]*)?\bActionKind\b"
)


_PYTHON_FENCE = re.compile(r"^```(?:python|py)\n(.*?)^```", re.MULTILINE | re.DOTALL)
_RETIRED_NAME = re.compile(r"\bStepType\b")


def _tracked_like(directory: str, pattern: str) -> list[Path]:
    """Files under ``directory``, minus local virtualenvs and caches."""
    return [
        path for path in (ROOT / directory).rglob(pattern)
        if not any(
            part.startswith(".") or part in {"node_modules", "site-packages", "__pycache__"}
            for part in path.relative_to(ROOT).parts
        )
    ]


@pytest.mark.parametrize("directory", ["utilities/zoo"])
def test_python_examples_use_importable_action_kind(directory: str) -> None:
    action_kind_uses: list[str] = []
    retired_uses: list[str] = []
    for source_path in _tracked_like(directory, "*.py"):
        source = source_path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(source, filename=str(source_path))
        except SyntaxError:
            # Some experiments use syntax newer than the oldest supported
            # Python (3.11 cannot parse PEP 701 f-strings). Check those as text.
            if re.search(r"\bStepType\b", source):
                retired_uses.append(str(source_path.relative_to(ROOT)))
            if re.search(r"\bActionKind\b", source):
                action_kind_uses.append(str(source_path.relative_to(ROOT)))
                match = _ACTION_KIND_IMPORT.search(source)
                assert match, f"{source_path} uses ActionKind without importing it"
                assert hasattr(importlib.import_module(match.group(1)), "ActionKind")
            continue
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        if "StepType" in names:
            retired_uses.append(str(source_path.relative_to(ROOT)))
        if "ActionKind" not in names:
            continue
        action_kind_uses.append(str(source_path.relative_to(ROOT)))
        imports = [
            node for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module in {"kyvvu", "kyvvu.schemas", "kyvvu_engine", "kyvvu_engine.schemas"}
            and any(alias.name == "ActionKind" for alias in node.names)
        ]
        assert imports, f"{source_path} uses ActionKind without importing it"
        for imported in imports:
            assert hasattr(importlib.import_module(imported.module), "ActionKind")

    assert not retired_uses, f"old enum still used in: {retired_uses}"
    assert action_kind_uses, f"{directory} has no ActionKind users"


def test_markdown_python_snippets_do_not_use_the_old_enum() -> None:
    """A README snippet is copied as often as a .py file is run.

    Prose may name the retired enum (the migration note does); a Python code
    fence may not, because pasting it fails with ImportError.
    """
    offenders: list[str] = []
    for markdown_path in _tracked_like(".", "*.md"):
        relative = markdown_path.relative_to(ROOT)
        if "changelog" in markdown_path.name.lower():
            continue
        text = markdown_path.read_text(encoding="utf-8")
        for fence in _PYTHON_FENCE.finditer(text):
            if _RETIRED_NAME.search(fence.group(1)):
                line = text.count("\n", 0, fence.start()) + 1
                offenders.append(f"{relative}:{line}")
    assert not offenders, f"old enum in Python snippets: {offenders}"
