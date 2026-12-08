"""Published platform constructors use the project selected by connect."""

import ast
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("framework", ["langchain", "langgraph", "crewai", "decorator", "pydantic-ai"])
@pytest.mark.parametrize("override", [False, True])
def test_platform_constructor_reads_project_settings(tmp_path: Path, framework: str, override: bool) -> None:
    page = ROOT / "frameworks" / f"kyvvu-{framework}" / "docs/index.md"
    blocks = re.findall(r"```python\n(.*?)\n```", page.read_text(), re.S)
    block = next(block for block in blocks if "settings=KyvvuSettings()" in block or "settings = KyvvuSettings()" in block)
    # Execute the published imports and constructor, before registration or a
    # model call could contact a service. Other statements set up the framework.
    statements = [
        node for node in ast.parse(block).body
        if (isinstance(node, ast.ImportFrom) and node.module in {"kyvvu", "kyvvu.schemas", "kyvvu_engine", "kyvvu_pydantic_ai"})
        or (isinstance(node, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id in {"settings", "kv", "config"} for target in node.targets
        ))
    ]
    source = ast.unparse(ast.Module(body=statements, type_ignores=[]))
    expression = "config" if framework == "pydantic-ai" else "kv._settings"
    source += f"\nresolved = {expression}\n"
    source += "assert resolved.api_key == 'doc-test-credential'\n"
    source += "assert resolved.api_url == 'https://governance.example.com'\n"
    source += f"assert resolved.agent_key == {'exported-agent' if override else 'connected-agent'!r}\n"
    if framework != "pydantic-ai":
        source += "assert resolved.environment == 'development'\n"
    (tmp_path / ".env").write_text(
        "KV_API_KEY=doc-test-credential\n"
        "KV_API_URL=https://governance.example.com\n"
        "KV_AGENT_KEY=connected-agent\n"
        "KV_ENVIRONMENT=development\n",
    )
    environ = {key: value for key, value in os.environ.items() if not key.startswith("KV_")}
    environ.pop("KYVVU_ENGINE_SKIP_DOTENV", None)
    if override:
        environ["KV_AGENT_KEY"] = "exported-agent"
    result = subprocess.run(
        [sys.executable, "-c", source], cwd=tmp_path, env=environ, capture_output=True, text=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
