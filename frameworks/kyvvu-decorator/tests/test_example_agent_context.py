"""The decorator README documents agent context."""
from pathlib import Path
ROOT = Path(__file__).resolve().parents[3]

def test_sdk_readme_documents_agent_context_without_enrich() -> None:
    readme = (ROOT / "frameworks/kyvvu-decorator/README.md").read_text()
    assert "enrich" not in readme
    assert "agent_version=" in readme
    assert "framework=" in readme
