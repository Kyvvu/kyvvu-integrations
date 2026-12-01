"""Claude hook tests can use the shared AAG batch checker."""

import runpy
from pathlib import Path


def test_repo_level_aag_checker_is_importable_by_claude_tests() -> None:
    root = Path(__file__).resolve().parents[3]
    support = runpy.run_path(str(root / "tests_support" / "aag_contract.py"))
    checker = support["load_checker"](root)
    assert support["checker_accepts"](checker, support["sample_batches"](root), root)
    assert not support["checker_accepts"](checker, support["invalid_kind_batches"](root), root)
