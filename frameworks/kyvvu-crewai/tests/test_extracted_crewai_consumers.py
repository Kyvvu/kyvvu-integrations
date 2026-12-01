"""CrewAI consumers install and import the extracted integration package."""

from __future__ import annotations

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[3]
EXAMPLE = ROOT / "examples/crewai-agent"
ZOO = sorted((ROOT / "utilities/zoo").glob("crewai-*/agent_kyvvu.py"))


def _imports_listener(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "kyvvu_crewai"
        and any(alias.name == "KyvvuCrewAIListener" for alias in node.names)
        for node in ast.walk(tree)
    )


def _legacy_imports(path: Path) -> list[int]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    return [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom)
        and (
            node.module == "kyvvu.integrations.crewai"
            or node.module == "kyvvu.integrations"
            and any(alias.name == "crewai" for alias in node.names)
        )
    ]


def _requirements(path: Path) -> set[str]:
    return {
        line.strip().split("[", 1)[0].split("=", 1)[0].split("<", 1)[0].split(">", 1)[0]
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    }


def test_core_sdk_no_longer_ships_crewai_code_template_or_tests() -> None:
    assert not (ROOT / "frameworks/kyvvu-decorator/kyvvu/integrations/crewai.py").exists()
    assert not (ROOT / "frameworks/kyvvu-decorator/kyvvu/templates/crewai.template.yaml").exists()
    assert not (ROOT / "frameworks/kyvvu-decorator/tests/integrations/crewai_integration").exists()


def test_example_and_zoo_agents_import_and_install_kyvvu_crewai() -> None:
    sources = ZOO
    assert ZOO, "the CrewAI zoo agents must be covered"
    for source in sources:
        assert _imports_listener(source), (
            f"{source} must import the public CrewAI listener"
        )
        assert "kyvvu-crewai" in _requirements(source.parent / "requirements.txt"), (
            source
        )




