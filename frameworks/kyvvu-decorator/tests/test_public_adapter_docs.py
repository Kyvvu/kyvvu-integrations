"""The custom integration guide teaches the public adapter contract."""

from __future__ import annotations

import ast
import re
from pathlib import Path


_GUIDE = Path(__file__).resolve().parents[3] / "frameworks/kyvvu-decorator/docs/custom.md"
_PRIVATE_METHODS = (
    "_emit_step", "_record_step", "_emit_task_start", "_emit_task_end",
    "_emit_task_error", "_resolve_root", "_safe_end_task",
    "_build_properties", "_on_block",
)


def test_custom_integration_guide_uses_the_public_adapter_api() -> None:
    """Examples import from kyvvu and explain package-owned template lookup."""
    guide = _GUIDE.read_text(encoding="utf-8")
    blocks = re.findall(r"```python\n(.*?)```", guide, re.S)
    imports = [
        node
        for block in blocks
        for node in ast.walk(ast.parse(block))
        if isinstance(node, ast.ImportFrom)
    ]

    assert any(
        node.module == "kyvvu" and any(alias.name == "FrameworkAdapter" for alias in node.names)
        for node in imports
    )
    assert not any((node.module or "").startswith(("kyvvu.", "kyvvu_engine")) for node in imports)
    assert "template_package" in guide
    assert not any(re.search(rf"\b{method}\b", guide) for method in _PRIVATE_METHODS)
