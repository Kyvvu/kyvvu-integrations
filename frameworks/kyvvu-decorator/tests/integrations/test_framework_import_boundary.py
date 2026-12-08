"""Framework integrations use public decorator integration names and engine capture helpers."""

from __future__ import annotations

import ast
from pathlib import Path

import kyvvu
import kyvvu_engine


_ROOT = Path(__file__).resolve().parents[4]
_SDK_INTEGRATIONS = _ROOT / "frameworks/kyvvu-decorator/kyvvu/integrations"
_EXTRACTED_PACKAGES = (
    ("kyvvu-langchain", "kyvvu_langchain"),
    ("kyvvu-crewai", "kyvvu_crewai"),
)
_ENGINE_CAPTURE_NAMES = frozenset({
    "to_ijson_capture", "capture_dict", "capture_step_name",
    "compliant_task_id", "compliant_action_id", "MAX_STRING_LENGTH",
    "MAX_COLLECTION_ITEMS", "MAX_DICT_ITEMS", "MAX_RECURSION_DEPTH",
    "MAX_REPR_LENGTH",
})
_PRIVATE_ADAPTER_MEMBERS = frozenset({
    "_match", "_emit_task_start", "_emit_task_end", "_emit_task_error",
    "_build_properties", "_tool_is_declared", "_on_block", "_emit_step",
    "_record_step", "_resolve_root", "_forget_root", "_end_task_once",
    "_enter_tool", "_exit_tool", "_task_is_open", "_close_after_block",
    "_safe_end_task", "_pending", "_owned_tasks", "_ended", "_template",
    "_start_time", "_root_run_id", "_runs_by_root", "_warned_unmatched",
})


def _framework_sources() -> list[Path]:
    """Find framework code before and after its move to separate packages."""
    paths = list(_SDK_INTEGRATIONS.rglob("*.py"))
    for distribution, package in _EXTRACTED_PACKAGES:
        for package_dir in (_ROOT / distribution / package, _ROOT / distribution / "src" / package):
            paths.extend(package_dir.rglob("*.py"))
    return sorted(paths)


def _private_core_uses(
    source: str, public_names: frozenset[str], *, check_subclass_surface: bool = True,
) -> list[str]:
    """Report imports and inherited member access that bypass the public API."""
    problems: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.ImportFrom):
            if node.level:
                # A relative import of a core symbol or private module is no
                # different from spelling its qualified kyvvu path.
                module = node.module or ""
                names = {alias.name for alias in node.names}
                if (
                    node.level > 1
                    or any(part.startswith("_") for part in module.split(".") if part)
                    or any(name.startswith("_") or name in public_names or name in {"kyvvu", "*"} for name in names)
                ):
                    problems.append(f"line {node.lineno}: from {'.' * node.level}{module} import ...")
            elif node.module == "kyvvu":
                for alias in node.names:
                    if alias.name not in public_names:
                        problems.append(f"line {node.lineno}: {alias.name!r} is not exported by kyvvu")
            elif node.module == "kyvvu_engine":
                for alias in node.names:
                    if alias.name not in _ENGINE_CAPTURE_NAMES:
                        problems.append(f"line {node.lineno}: {alias.name!r} is not an engine capture export")
            elif node.module and node.module.startswith(("kyvvu.", "kyvvu_engine.")):
                problems.append(f"line {node.lineno}: from {node.module} import ...")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "kyvvu" or alias.name.startswith(("kyvvu.", "kyvvu_engine")):
                    problems.append(f"line {node.lineno}: import {alias.name}")
        elif isinstance(node, ast.Attribute):
            if check_subclass_surface and isinstance(node.value, ast.Name) and node.value.id == "self":
                if node.attr in _PRIVATE_ADAPTER_MEMBERS:
                    problems.append(f"line {node.lineno}: self.{node.attr}")
            elif (
                isinstance(node.value, ast.Attribute)
                and isinstance(node.value.value, ast.Name)
                and node.value.value.id == "self"
                and node.value.attr == "kv"
                and node.attr.startswith("_")
            ):
                problems.append(f"line {node.lineno}: self.kv.{node.attr}")
        elif check_subclass_surface and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _PRIVATE_ADAPTER_MEMBERS:
                problems.append(f"line {node.lineno}: override {node.name}")
    return problems


def test_framework_code_uses_public_sdk_and_engine_capture_contracts() -> None:
    """A framework package cannot reach decorator integration internals or engine submodules."""
    public_names = frozenset(kyvvu.__all__)
    assert _ENGINE_CAPTURE_NAMES <= frozenset(kyvvu_engine.__all__)
    assert _private_core_uses("from kyvvu.exceptions import KyvvuConfigError", public_names)
    assert _private_core_uses("from kyvvu_engine import PolicyEngine", public_names)
    assert not _private_core_uses("from kyvvu_engine import capture_dict", public_names)
    assert _private_core_uses("from kyvvu_engine.capture import capture_dict", public_names)
    assert _private_core_uses("from ._base import FrameworkAdapter", public_names)
    assert _private_core_uses("from ..exceptions import KyvvuConfigError", public_names)
    assert _private_core_uses("from . import _base", public_names)
    assert _private_core_uses("from . import *", public_names)

    files = _framework_sources()
    assert files, "no framework integration source files found"
    problems = [
        f"{path.relative_to(_ROOT)}: {problem}"
        for path in files
        for problem in _private_core_uses(
            path.read_text(encoding="utf-8"), public_names,
            check_subclass_surface=path.name not in {"_base.py", "decorator.py", "__init__.py"},
        )
    ]
    assert not problems, "framework integrations must use public kyvvu names:\n" + "\n".join(problems)
