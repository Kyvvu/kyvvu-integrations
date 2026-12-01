"""The SDK and its conformance job use one documented AAG checker."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import runpy
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest

import test_aag_conformance as core_conformance
from test_aag_conformance import _decorator_batches, _manual_batches


ROOT = Path(__file__).resolve().parents[3]
SUPPORT = runpy.run_path(str(ROOT / "tests_support" / "aag_contract.py"))


def _core_batches() -> list[Any]:
    return _decorator_batches() + _manual_batches()


def test_aag_contract_files_exist_once_at_repo_level() -> None:
    fixtures = SUPPORT["fixture_paths"](ROOT)
    assert set(fixtures) == {
        "action.schema.json", "vocabulary.yaml", "otlp-mapping.md",
        "pin.json", "allowed_differences.yaml",
    }
    assert not (ROOT / "frameworks/kyvvu-decorator" / "tests" / "aag").exists()


def test_decorator_and_add_step_batches_pass_the_documented_checker() -> None:
    checker = SUPPORT["load_checker"](ROOT)
    assert SUPPORT["checker_accepts"](checker, _core_batches(), ROOT)


def test_shared_checker_rejects_unlisted_export_fields() -> None:
    checker = SUPPORT["load_checker"](ROOT)
    batches = deepcopy(_manual_batches())
    batches[0].steps[0]["unexpected_field"] = "outside the AAG schema"
    assert not SUPPORT["checker_accepts"](checker, batches, ROOT)


def test_shared_checker_rejects_missing_required_action_fields() -> None:
    checker = SUPPORT["load_checker"](ROOT)
    batches = deepcopy(_manual_batches())
    del batches[0].steps[0]["kind"]
    assert not SUPPORT["checker_accepts"](checker, batches, ROOT)


def test_shared_checker_rejects_invalid_aag_action_kinds() -> None:
    checker = SUPPORT["load_checker"](ROOT)
    batches = deepcopy(_manual_batches())
    batches[0].steps[0]["kind"] = "step.not_in_aag"
    assert not SUPPORT["checker_accepts"](checker, batches, ROOT)


def test_core_decorator_and_add_step_conformance_calls_the_shared_checker(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = SUPPORT["load_checker"](ROOT)
    module = importlib.import_module(SUPPORT["checker_module_name"](ROOT))
    cases = [
        value for name, value in vars(core_conformance).items()
        if name.startswith("test_") and "decorator" in name
        and ("manual" in name or "add_step" in name) and "aag" in name
    ]
    assert len(cases) == 1, "Keep one core decorator and add_step AAG conformance case"

    class CheckerReached(Exception):
        pass

    def stop_at_checker(*_args: Any, **_kwargs: Any) -> None:
        raise CheckerReached

    monkeypatch.setattr(module, "check_batches", stop_at_checker)
    for name, value in list(vars(core_conformance).items()):
        if value is checker:
            monkeypatch.setattr(core_conformance, name, stop_at_checker)
    case = cases[0]
    args = ("full",) if "log_payloads" in inspect.signature(case).parameters else ()
    with pytest.raises(CheckerReached):
        case(*args)




def test_conformance_guide_names_the_shared_checker_and_fixture_paths() -> None:
    guide = (ROOT / "docs" / "AAG-CONFORMANCE.md").read_text()
    fixtures = SUPPORT["fixture_paths"](ROOT)
    assert "frameworks/kyvvu-decorator/tests/aag" not in guide
    assert str(fixtures["pin.json"].relative_to(ROOT)) in guide
    assert str(fixtures["allowed_differences.yaml"].relative_to(ROOT)) in guide
    assert SUPPORT["checker_module_name"](ROOT)
    for term in ("kyvvu-crewai", "conftest.py", "sys.path", "jsonschema", "pyyaml"):
        assert term in guide.lower()








def test_outside_workspace_test_setup_imports_the_shared_checker() -> None:
    project = ROOT / "frameworks/kyvvu-crewai"
    conftest = project / "tests" / "conftest.py"
    assert conftest.is_file(), "CrewAI tests need a conftest that adds the repo root to sys.path"
    module_name = SUPPORT["checker_module_name"](ROOT)
    script = (
        "import importlib, runpy, sys\n"
        "runpy.run_path('tests/conftest.py')\n"
        "importlib.import_module(sys.argv[1])\n"
    )
    result = subprocess.run(  # noqa: S603 - fixed interpreter and documented module name
        [sys.executable, "-I", "-c", script, module_name],
        cwd=project, capture_output=True, text=True, check=False,
    )
    assert result.returncode == 0, result.stderr
