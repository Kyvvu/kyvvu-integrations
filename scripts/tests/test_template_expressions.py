# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""An expression in a behavior template reads a field or calls a named function.

Loops, conditions and regular expressions belong in a named function in
`kyvvu-templates`, with a test. The rule is in the README of that package.
"""

import ast
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
TEMPLATES = sorted(
    path for folder in ("frameworks", "harnesses", "utilities/skeletons")
    for path in (ROOT / folder).glob("*/*/templates/*.template.yaml")
)
REGEX_FUNCTIONS = {"search", "fullmatch", "split", "sub"}


def expressions(value: object) -> list[str]:
    if isinstance(value, dict):
        return [value["$expr"]] if "$expr" in value else [found for item in value.values() for found in expressions(item)]
    return [found for item in value for found in expressions(item)] if isinstance(value, list) else []


def problem(expression: str) -> str:
    """Return what does not belong in the expression, or an empty string."""
    for node in ast.walk(ast.parse(expression, mode="eval")):
        if isinstance(node, ast.ListComp | ast.DictComp | ast.SetComp | ast.GeneratorExp):
            return "a loop"
        if isinstance(node, ast.IfExp):
            return "a condition"
        if isinstance(node, ast.Dict) and any(isinstance(key, ast.Constant) and not isinstance(key.value, str) for key in node.keys):
            return "a condition, written as a table"
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in REGEX_FUNCTIONS:
            return "a regular expression"
    return ""


def test_every_integration_has_a_template_to_check() -> None:
    assert len(TEMPLATES) >= 8


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda path: path.name)
def test_expressions_hold_no_logic(path: Path) -> None:
    found = {text: problem(text) for text in expressions(yaml.safe_load(path.read_text(encoding="utf-8"))) if problem(text)}
    assert not found, f"Move this to a named function in shared/kyvvu-templates, with a test: {found}"


def test_every_template_has_the_same_secret_files() -> None:
    templates = {path.name: yaml.safe_load(path.read_text(encoding="utf-8")) for path in TEMPLATES}
    found = {name: files for name, data in templates.items() if (files := data.get("context", {}).get("secret_files"))}
    assert len(found) == 8
    assert len({str(files) for files in found.values()}) == 1, "Change the list in every template"


@pytest.mark.parametrize("expression", [
    "[item for item in raw]", "{key: 1 for key in raw}", "1 if raw else 2", "{True: 1}.get(raw)", "search('a', raw)",
])
def test_the_check_finds_logic(expression: str) -> None:
    assert problem(expression)
