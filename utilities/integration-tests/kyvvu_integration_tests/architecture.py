"""Static boundaries complement the suite's observed runtime checks."""
from __future__ import annotations

import ast
from pathlib import Path
import re

HTTP_CLIENTS = {"httpx", "requests", "aiohttp", "urllib.request", "urllib3", "http.client", "httpcore"}
ENGINE_BUILDERS = {"KyvvuRunner", "PolicyEngine", "Kyvvu", "build_runner", "build_guardian", "KyvvuRunner.create_app"}


def sources(module: Path) -> list[tuple[Path, ast.Module]]:
    return [(path, ast.parse(path.read_text())) for path in sorted(module.rglob("*.py"))]


def imports(tree: ast.Module) -> set[str]:
    return {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names} | {
        node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module
    } | {f"{node.module}.{alias.name}" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
         and node.module for alias in node.names}


def aliases(tree: ast.Module) -> dict[str, str]:
    return {alias.asname or alias.name: alias.name for node in ast.walk(tree)
            if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}


def check_platform_boundary(module: Path) -> None:
    for path, tree in sources(module):
        clients = imports(tree) & HTTP_CLIENTS
        # An agent's HTTP/1.1 framing on AF_UNIX is its local sidecar transport.
        if clients == {"http.client"} and "AF_UNIX" in path.read_text() and "AF_INET" not in path.read_text():
            clients = set()
        assert not clients, f"step 8: {path.name}: imports HTTP client {sorted(clients)}"
        docstrings = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)
                      and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                assert not re.search(r"/api/(?:v\d+/)?(?:agents|policies|traces|tasks|incidents)", node.value), (
                    f"step 8: {path.name}:{node.lineno}: names platform endpoint"
                )


def check_framework_boundary(module: Path, dependencies: list[str]) -> None:
    assert not any(re.search(r"kyvvu[-_]engine\[[^]]*\bserve\b", item) for item in dependencies), (
        "step 9: framework depends on kyvvu-engine[serve]"
    )
    for path, tree in sources(module):
        modules = imports(tree)
        assert not modules & {"subprocess", "multiprocessing"}, f"step 9: {path.name}: process creation import"
        assert not modules & {"socket", "socketserver"}, f"step 9: {path.name}: socket import"
        imported = aliases(tree)
        forbidden = {"system", "popen", "fork", "posix_spawn", "spawnv", "execv"}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                assert not ("os" in modules and imported.get(node.func.id) in forbidden), (
                    f"step 9: {path.name}:{node.lineno}: process creation"
                )
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert not (isinstance(node.func.value, ast.Name) and node.func.value.id == "os"
                            and node.func.attr in {"system", "popen", "fork", "posix_spawn", "spawnv", "execv"}), (
                    f"step 9: {path.name}:{node.lineno}: process creation"
                )


def _local_imports(tree: ast.Module, name: str, entry: str) -> set[str]:
    result: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            result.update(alias.name.removeprefix(name + ".") for alias in node.names
                          if alias.name.startswith(name + "."))
        if isinstance(node, ast.ImportFrom) and node.level:
            parent = entry.split(".")[:-node.level]
            parts = parent + ([node.module] if node.module else [])
            if node.module:
                result.add(".".join(parts))
            else:
                result.update(".".join(parts + [alias.name]) for alias in node.names)
        if isinstance(node, ast.ImportFrom) and not node.level and node.module:
            if node.module == name:
                result.update(alias.name for alias in node.names)
            elif node.module.startswith(name + "."):
                result.add(node.module.removeprefix(name + "."))
    return result


def _module_file(module: Path, entry: str) -> Path:
    candidate = module / entry.replace(".", "/")
    source = candidate.with_suffix(".py")
    return source if source.is_file() else candidate / "__init__.py"


def check_hook_boundary(module: Path, name: str, entries: list[str]) -> None:
    assert entries, "step 9: declare the installed hook entry modules"
    pending = [*entries, *(["__init__"] if (module / "__init__.py").is_file() else [])]
    visited: set[str] = set()
    while pending:
        entry = pending.pop()
        if entry in visited:
            continue
        visited.add(entry)
        path = _module_file(module, entry)
        assert path.is_file(), f"step 9: missing hook module {entry}"
        tree = ast.parse(path.read_text())
        imported = aliases(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                function = node.func.id if isinstance(node.func, ast.Name) else (
                    node.func.attr if isinstance(node.func, ast.Attribute) else ""
                )
                function = imported.get(function, function)
                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    owner = imported.get(node.func.value.id, node.func.value.id)
                    if owner == "KyvvuRunner" and node.func.attr == "create_app":
                        function = f"{owner}.create_app"
                assert function not in ENGINE_BUILDERS, f"step 9: {path.name}: hook builds {function}"
            if isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    field = target.id if isinstance(target, ast.Name) else (
                        target.attr if isinstance(target, ast.Attribute) else ""
                    )
                    assert field.lower() not in {
                        "task_state", "session_state", "_policy_cache", "resident_runner", "resident_client",
                        "_tasks", "pending_steps", "owned_tasks",
                    }, f"step 9: {path.name}: hook holds state ({field})"
        relative_entry = entry + ".__init__" if path.name == "__init__.py" and entry != "__init__" else entry
        pending.extend(local for local in _local_imports(tree, name, relative_entry)
                       if _module_file(module, local).is_file())
