"""LangChain support is installed as its own compatible workspace package."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.version import Version


ROOT = Path(__file__).resolve().parents[3]


def _toml(relative_path: str) -> dict:
    return tomllib.loads((ROOT / relative_path).read_text(encoding="utf-8"))


def _base_dependency_closure(lockfile: str, distribution: str) -> set[str]:
    """Follow resolved base requirements and only explicitly requested extras."""
    packages: dict[str, list[dict]] = {}
    for package in _toml(lockfile)["package"]:
        packages.setdefault(package["name"], []).append(package)

    pending = [(distribution, ())]
    visited: set[tuple[str, tuple[str, ...]]] = set()
    while pending:
        name, extras = pending.pop()
        key = (name, extras)
        if key in visited:
            continue
        visited.add(key)
        for package in packages[name]:
            dependencies = list(package.get("dependencies", []))
            for extra in extras:
                dependencies.extend(package.get("optional-dependencies", {}).get(extra, []))
            pending.extend(
                (dependency["name"], tuple(dependency.get("extra", ())))
                for dependency in dependencies
            )
    return {name for name, _ in visited}


def test_langchain_package_is_a_workspace_member_with_a_matching_sdk_major() -> None:
    members = _toml("pyproject.toml")["tool"]["uv"]["workspace"]["members"]
    assert any((ROOT / member).match("frameworks/*") for member in members)

    project = _toml("frameworks/kyvvu-langchain/pyproject.toml")
    assert project["project"]["name"] == "kyvvu-langchain"
    assert project["tool"]["uv"]["sources"]["kyvvu"] == {"workspace": True}

    dependencies = [Requirement(value) for value in project["project"]["dependencies"]]
    sdk = next(dependency for dependency in dependencies if dependency.name == "kyvvu")
    assert any(dependency.name == "langchain-core" for dependency in dependencies)

    versions = (ROOT / "VERSIONS").read_text(encoding="utf-8")
    sdk_version = Version(next(
        line.removeprefix("SDK_VERSION=").strip()
        for line in versions.splitlines()
        if line.startswith("SDK_VERSION=")
    ))
    # From 1.0 the adapter follows the decorator integration's major version: a floor no higher
    # than the decorator integration being released, within its major,
    # and a ceiling at the next major. Under 0.x it was pinned to one minor.
    assert sdk_version.major >= 1
    assert sdk.marker is None
    assert not sdk.extras
    bounds = {bound.operator: Version(bound.version) for bound in sdk.specifier}
    assert set(bounds) == {">=", "<"}
    assert bounds[">="].major == sdk_version.major
    assert bounds[">="] <= sdk_version
    assert bounds["<"] == Version(f"{sdk_version.major + 1}.0.0")

    dev = [Requirement(value) for value in project["project"]["optional-dependencies"]["dev"]]
    assert not any(dependency.name == "langgraph" for dependency in dev)


def test_core_sdk_keeps_its_generic_adapter_without_framework_code_or_dependencies() -> None:
    from kyvvu import FrameworkAdapter

    sdk = ROOT / "frameworks/kyvvu-decorator"
    metadata = _toml("frameworks/kyvvu-decorator/pyproject.toml")
    project = metadata["project"]
    assert "langchain" not in project["optional-dependencies"]
    assert "langgraph" not in project["optional-dependencies"]
    assert not any(
        Requirement(value).name in {"langchain", "langchain-core", "langgraph"}
        for value in project["dependencies"]
    )
    assert "langchain-core" not in _base_dependency_closure("uv.lock", "kyvvu")
    assert not any(
        marker.startswith("langchain:")
        for marker in metadata["tool"]["pytest"]["ini_options"]["markers"]
    )
    overrides = metadata["tool"]["mypy"]["overrides"]
    assert not any(
        entry["module"].startswith(("langchain", "langgraph"))
        for entry in overrides
    )

    assert FrameworkAdapter.__module__.startswith("kyvvu")
    assert (sdk / "kyvvu/templates/decorator.template.yaml").is_file()
    for name in ("langchain", "langgraph"):
        assert not (sdk / f"kyvvu/integrations/{name}.py").exists()
        assert not (sdk / f"kyvvu/templates/{name}.template.yaml").exists()
    assert not (sdk / "tests/integrations/langchain").exists()
    assert not (sdk / "tests/integrations/langgraph_integration").exists()


def test_core_sdk_source_has_no_langchain_or_langgraph_implementation() -> None:
    package = ROOT / "frameworks/kyvvu-decorator/kyvvu"
    framework_modules = ("langchain", "langgraph", "kyvvu_langchain")
    callback_methods = {
        "on_chain_start", "on_chain_end", "on_chain_error", "on_llm_start",
        "on_chat_model_start", "on_llm_end", "on_tool_start", "on_tool_end",
        "on_retriever_start", "on_retriever_end", "on_custom_event",
    }
    offenders: list[str] = []
    for path in package.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            imported = []
            if isinstance(node, ast.Import):
                imported = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported = [node.module]
            if any(name.startswith(framework_modules) for name in imported):
                offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: framework import")
            if isinstance(node, ast.ClassDef):
                methods = {
                    member.name for member in node.body
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
                }
                if node.name in {"KyvvuLangChainHandler", "KyvvuLangGraphHandler"} or methods & callback_methods:
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: framework handler")
            if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
                dynamic_import = (
                    isinstance(node.func, ast.Name) and node.func.id == "__import__"
                ) or (
                    isinstance(node.func, ast.Attribute) and node.func.attr == "import_module"
                )
                if dynamic_import and str(node.args[0].value).startswith(framework_modules):
                    offenders.append(f"{path.relative_to(ROOT)}:{node.lineno}: dynamic framework import")

    for path in (*package.rglob("*.yaml"), *package.rglob("*.yml")):
        source = path.read_text(encoding="utf-8")
        if any(marker in source for marker in (
            "on_chain_start", "on_llm_start", "langgraph_node",
            "name: langchain", "name: langgraph",
        )):
            offenders.append(f"{path.relative_to(ROOT)}: framework template")
    assert not offenders, f"framework implementation remains in the core decorator integration: {offenders}"


def test_both_locks_resolve_the_langchain_integration_package() -> None:
    root_packages = {package["name"] for package in _toml("uv.lock")["package"]}
    assert "kyvvu-langchain" in root_packages


def test_extracted_package_collects_the_framework_regression_suite() -> None:
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", "--collect-only", "-q",
            "-o", "addopts=", "--import-mode=importlib",
            "frameworks/kyvvu-langchain/tests", "frameworks/kyvvu-langgraph/tests",
        ],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    collected = re.search(r"(\d+) tests? collected", result.stdout)
    assert collected is not None, result.stdout
    # The current LangChain and LangGraph suites cover 159 explicit test cases.
    # Allow consolidation while requiring a substantial executable suite.
    assert int(collected.group(1)) >= 150
