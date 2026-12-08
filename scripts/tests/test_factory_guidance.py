"""Factory checkout references and copied skeletons work from the documented base."""

import re
import subprocess
import sys
from pathlib import Path

import pytest

from test_integration_layout import _example_package

ROOT = Path(__file__).resolve().parents[2]
# These paths describe files inside the integration being authored.
PACKAGE_DIRECTORIES = {"events", "examples", "tests", "docs", "skill", "templates", "manifests"}


@pytest.mark.parametrize("document", ["AGENT-INSTRUCTIONS.md", "README.md"])
def test_factory_document_paths_exist(document):
    path = ROOT / "utilities" / document
    text = path.read_text()
    missing = []
    for code in re.findall(r"`([^`\n]+)`", text):
        for reference in code.split():
            if "/" not in reference or reference.startswith(("~", "https://", "--")):
                continue
            if reference.startswith(("<", "kyvvu_<")) or reference.split("/")[0] in PACKAGE_DIRECTORIES:
                continue
            pattern = re.sub(r"<[^>]+>", "*", reference)
            if not any(ROOT.glob(pattern)):
                missing.append(reference)
    for reference in re.findall(r"\]\(([^)]+)\)", re.sub(r"`[^`]+`", "", text)):
        if not reference.startswith("https://"):
            assert (path.parent / reference.split("#")[0]).exists(), reference
    assert not missing, f"{document}: missing repository paths: {missing}"


@pytest.mark.parametrize("kind", ["framework", "harness"])
def test_copied_skeleton_resolves_editable_templates(tmp_path, kind):
    package = _example_package(tmp_path, kind)
    # Mirror the workspace sibling layout, including the editable template source.
    shared = tmp_path / "shared"
    shared.mkdir()
    (shared / "kyvvu-templates").symlink_to(ROOT / "shared/kyvvu-templates", target_is_directory=True)
    (package / "kyvvu_example/mapper.py").write_text(
        'from kyvvu_templates import BehaviorTemplate\n'
        'def load() -> BehaviorTemplate:\n'
        '    return BehaviorTemplate({"name": "probe", "rules": []})\n'
    )
    result = subprocess.run(
        [sys.executable, "-m", "mypy", "--strict", "kyvvu_example"],
        cwd=package, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
