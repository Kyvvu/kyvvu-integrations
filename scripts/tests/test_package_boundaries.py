"""Keep the integration packages' Kyvvu dependencies pointing one way.

Copy this test with scripts/tests when splitting repositories: absent packages
are ignored, and each present package is checked independently of its siblings.
"""

import ast
import re
import shlex
from pathlib import Path

import pytest
import tomllib

from workspace_support import integration_names, shared_names

ROOT = Path(__file__).resolve().parents[2]
RULE = "package boundaries dependency rule: engine -> none; CLI/API -> engine; integrations -> engine and integrations"


def _name(requirement: str) -> str:
    return re.split(r"[\s\[<>=!~;@]", requirement, maxsplit=1)[0].lower().replace("_", "-")


IGNORED = {".venv", "node_modules", "build", "dist", "__pycache__", ".git"}


def _project_files():
    return sorted(
        path for path in ROOT.rglob("pyproject.toml") if not IGNORED.intersection(path.relative_to(ROOT).parts)
    )


def _module_dependency(module):
    return module.split(":")[0].split(".")[0].replace("_", "-")


def _call_modules(node, aliases):
    if not isinstance(node, ast.Call):
        return []
    spelling = ast.unparse(node.func)
    head, dot, tail = spelling.partition(".")
    spelling = aliases.get(head, head) + dot + tail
    first = (
        node.args[0]
        if node.args
        else next(
            (keyword.value for keyword in node.keywords if keyword.arg in {"name", "args"}),
            None,
        )
    )
    if spelling in {"importlib.import_module", "__import__"}:
        return [first.value] if isinstance(first, ast.Constant) and isinstance(first.value, str) else []
    if spelling not in {
        "subprocess.run",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "subprocess.Popen",
        "os.system",
        "os.popen",
    }:
        return []
    if isinstance(first, (ast.List, ast.Tuple)):
        argv = [
            item.value if isinstance(item, ast.Constant) and isinstance(item.value, str) else "" for item in first.elts
        ]
    elif isinstance(first, ast.Constant) and isinstance(first.value, str):
        argv = shlex.split(first.value)
    else:
        return []
    if not argv:
        return []
    if "-m" in argv and argv.index("-m") + 1 < len(argv):
        return [argv[argv.index("-m") + 1]]
    command = Path(argv[0]).name
    return ["kyvvu_cli" if command == "kyvvu" else command]


def test_package_boundaries() -> None:
    integrations = integration_names(ROOT) | shared_names(ROOT)
    assert not integrations & {"kyvvu-cli", "kyvvu-engine"}, RULE
    allowed = {
        "kyvvu-integration-tests": {"kyvvu-engine"} | integrations,
        "kyvvu-release-rehearsal": set(),
        **{name: {"kyvvu-engine", "kyvvu-integration-tests"} | integrations - {name} for name in integrations},
    }
    errors = []
    for project_file in _project_files():
        data = tomllib.loads(project_file.read_text())
        project = data.get("project", {})
        name = project.get("name", "")
        if name not in allowed:
            assert not (name == "kyvvu" or name.startswith("kyvvu-")), (
                f"{RULE}: {name} must be a discovered integration or shared package"
            )
            continue
        requirements = list(project.get("dependencies", []))
        for extra in project.get("optional-dependencies", {}).values():
            requirements.extend(extra)
        for group in data.get("dependency-groups", {}).values():
            requirements.extend(item for item in group if isinstance(item, str))
        dependencies = {_name(item) for item in requirements}
        dependencies.update(_name(item) for item in data.get("tool", {}).get("uv", {}).get("sources", {}))
        targets = list(project.get("scripts", {}).values()) + list(project.get("gui-scripts", {}).values())
        for entries in project.get("entry-points", {}).values():
            targets.extend(entries.values())
        dependencies.update(_module_dependency(target) for target in targets if _module_dependency(target) != name)
        mypy_paths = data.get("tool", {}).get("mypy", {}).get("mypy_path", [])
        if isinstance(mypy_paths, str):
            mypy_paths = mypy_paths.split(":")
        # A sibling on the type checker's search path is also a dependency.
        for path in mypy_paths:
            sibling = Path(path).name
            dependencies.add("kyvvu" if sibling in {"kyvvu-sdk", "kyvvu-decorator"} else sibling)
        for source in project_file.parent.rglob("*.py"):
            if IGNORED.intersection(source.relative_to(ROOT).parts):
                continue
            # The closest project owns a source file.
            if any(
                parent != project_file.parent and (parent / "pyproject.toml").is_file()
                for parent in source.parents
                if parent.is_relative_to(project_file.parent)
            ):
                continue
            tree = ast.parse(source.read_text(), filename=str(source))
            aliases = {}
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    aliases.update({alias.asname or alias.name: alias.name for alias in node.names})
                elif isinstance(node, ast.ImportFrom) and node.module:
                    aliases.update({alias.asname or alias.name: f"{node.module}.{alias.name}" for alias in node.names})
            for node in ast.walk(tree):
                modules = _call_modules(node, aliases)
                if isinstance(node, ast.Import):
                    modules = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                    modules = [node.module]
                for module in modules:
                    dependency = _module_dependency(module)
                    if (
                        dependency != name
                        and dependency not in allowed[name]
                        and (dependency == "kyvvu" or dependency.startswith("kyvvu-"))
                    ):
                        errors.append(f"{source.relative_to(ROOT)}:{node.lineno}: {name} imports {dependency}")
        for dependency in sorted(dependencies):
            if (dependency == "kyvvu" or dependency.startswith("kyvvu-")) and dependency not in allowed[name]:
                errors.append(f"{project_file.relative_to(ROOT)}: {name} depends on {dependency}")
    assert not errors, RULE + "\n" + "\n".join(errors)


@pytest.mark.parametrize(
    "settings",
    [
        '[project.optional-dependencies]\ndev = ["kyvvu-cli>=2"]\n',
        "[tool.uv.sources]\nkyvvu-cli = {workspace = true}\n",
        '[tool.mypy]\nmypy_path = ["../kyvvu-cli"]\n',
    ],
)
def test_guard_rejects_forbidden_dependency_and_test_import(tmp_path, monkeypatch, settings) -> None:
    package = tmp_path / "harnesses" / "kyvvu-claude"
    package.mkdir(parents=True)
    (package / "integration.yaml").write_text("kind: harness\n")
    (package / "pyproject.toml").write_text('[project]\nname = "kyvvu-claude"\n' + settings)
    (package / "test_example.py").write_text("from kyvvu_cli.doctor import Check\n")
    monkeypatch.setitem(test_package_boundaries.__globals__, "ROOT", tmp_path)
    with pytest.raises(AssertionError, match="package boundaries dependency rule") as error:
        test_package_boundaries()
    assert "depends on kyvvu-cli" in str(error.value)
    assert "test_example.py:1" in str(error.value)


@pytest.mark.parametrize("location", ["", "nested/integration"])
@pytest.mark.parametrize(
    "metadata,source",
    [
        ('dependencies = ["kyvvu-cli"]\n', ""),
        ('[tool.mypy]\nmypy_path = ["../kyvvu-cli"]\n', ""),
        ("", "import kyvvu_cli\n"),
        ("", 'import subprocess\nsubprocess.run(args=["kyvvu", "doctor"])\n'),
        ("", 'import importlib\nimportlib.import_module(name="kyvvu_cli")\n'),
        ("", "from kyvvu_cli import main\n"),
        ("", 'from importlib import import_module as load\nload("kyvvu_cli")\n'),
        ("", 'from subprocess import run as invoke\ninvoke(["kyvvu", "doctor"])\n'),
        ('[project.gui-scripts]\nbad = "kyvvu_cli.main:app"\n', ""),
        ('[dependency-groups]\ntest = ["kyvvu-cli"]\n', ""),
        ('[project.optional-dependencies]\ndev = ["kyvvu-cli"]\n', ""),
        ("[tool.uv.sources]\nkyvvu_cli = {workspace = true}\n", ""),
        ('[project.scripts]\nbad = "kyvvu_cli.main:app"\n', ""),
        ('[project.entry-points."other"]\nbad = "kyvvu_cli.main:app"\n', ""),
        ("", 'import importlib\nimportlib.import_module("kyvvu_cli")\n'),
        ("", '__import__("kyvvu_cli.main")\n'),
        ("", 'import subprocess\nsubprocess.run(["kyvvu", "doctor"])\n'),
        (
            "",
            'import subprocess, sys\nsubprocess.run([sys.executable, "-m", "kyvvu_cli"])\n',
        ),
        ("", 'import subprocess\nsubprocess.run("kyvvu doctor", shell=True)\n'),
    ],
)
def test_each_forbidden_reference_is_rejected(tmp_path, monkeypatch, metadata, source, location):
    package = tmp_path / location
    package.mkdir(parents=True, exist_ok=True)
    (package / "pyproject.toml").write_text('[project]\nname = "kyvvu-integration-tests"\n' + metadata)
    (package / "test_example.py").write_text(source)
    monkeypatch.setitem(test_package_boundaries.__globals__, "ROOT", tmp_path)
    with pytest.raises(AssertionError, match="package boundaries dependency rule"):
        test_package_boundaries()


def test_root_project_and_plugin_discovery(tmp_path, monkeypatch):
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "kyvvu-integration-tests"\n'
        '[project.entry-points."kyvvu.cli_plugins"]\nfactory = "kyvvu_integration_tests.plugin:plugin"\n'
    )
    (tmp_path / "plugin.py").write_text(
        'from importlib.metadata import entry_points\nentry_points(group="kyvvu.cli_plugins")\n'
    )
    ignored = tmp_path / "node_modules" / "bad"
    ignored.mkdir(parents=True)
    (ignored / "pyproject.toml").write_text("invalid toml")
    monkeypatch.setitem(test_package_boundaries.__globals__, "ROOT", tmp_path)
    test_package_boundaries()
    (tmp_path / "bad.py").write_text("import kyvvu_cli\n")
    with pytest.raises(AssertionError, match="package boundaries dependency rule"):
        test_package_boundaries()


@pytest.mark.parametrize("folder", ["frameworks", "harnesses"])
def test_new_integration_is_discovered_and_checked(tmp_path, monkeypatch, folder):
    package = tmp_path / folder / "kyvvu-new-host"
    package.mkdir(parents=True)
    (package / "integration.yaml").write_text("kind: framework\n")
    (package / "pyproject.toml").write_text(
        '[project]\nname = "kyvvu-new-host"\ndependencies = ["kyvvu-engine"]\n'
    )
    monkeypatch.setitem(test_package_boundaries.__globals__, "ROOT", tmp_path)
    test_package_boundaries()
    (package / "capture.py").write_text("import kyvvu_cli\n")
    with pytest.raises(AssertionError, match="imports kyvvu-cli"):
        test_package_boundaries()


def test_manifest_cannot_reclassify_cli_as_an_integration(tmp_path, monkeypatch):
    package = tmp_path / "frameworks" / "cli"
    package.mkdir(parents=True)
    (package / "integration.yaml").write_text("kind: framework\n")
    (package / "pyproject.toml").write_text('[project]\nname = "kyvvu-cli"\n')
    monkeypatch.setitem(test_package_boundaries.__globals__, "ROOT", tmp_path)
    with pytest.raises(AssertionError, match="package boundaries dependency rule"):
        test_package_boundaries()
