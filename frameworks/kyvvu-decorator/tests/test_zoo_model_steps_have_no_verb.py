"""Zoo model steps use the verb-free model action accepted by the decorator integration."""

import ast
from pathlib import Path

import pytest


REPO = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize(
    "example",
    ["openai-agents", "plain-python"],
)
def test_zoo_model_steps_omit_verb(example: str) -> None:
    source_path = REPO / "utilities/zoo" / example / "agent_kyvvu.py"
    tree = ast.parse(source_path.read_text(encoding="utf-8"), filename=str(source_path))

    def is_model_kind(node: ast.expr) -> bool:
        return isinstance(node, ast.Attribute) and node.attr == "step_model"

    model_steps = [
        decorator
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        for decorator in node.decorator_list
        if isinstance(decorator, ast.Call)
        and isinstance(decorator.func, ast.Attribute)
        and decorator.func.attr == "step"
        and (
            bool(decorator.args) and is_model_kind(decorator.args[0])
            or any(
                keyword.arg == "kind" and is_model_kind(keyword.value)
                for keyword in decorator.keywords
            )
        )
    ]

    assert model_steps, f"{source_path} has no decorated model step"
    for decorator in model_steps:
        kind_is_keyword = any(keyword.arg == "kind" for keyword in decorator.keywords)
        allowed_positional_args = 0 if kind_is_keyword else 1
        assert len(decorator.args) == allowed_positional_args, (
            f"{source_path}:{decorator.lineno}: model step has a verb"
        )
        assert not any(keyword.arg == "verb" for keyword in decorator.keywords), (
            f"{source_path}:{decorator.lineno}: model step has a verb"
        )
