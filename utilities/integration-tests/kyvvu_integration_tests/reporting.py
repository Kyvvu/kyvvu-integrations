"""Pytest plugin: a skipped or absent step can never grant verified status."""
from __future__ import annotations

from dataclasses import dataclass, field
import ast
import json
import os
from pathlib import Path
import re
from typing import Any

import pytest


@dataclass
class Evidence:
    steps: dict[int, list[str]] = field(default_factory=dict)
    passed: set[str] = field(default_factory=set)
    # A parametrized test passes only when none of its variants failed.
    not_passed: set[str] = field(default_factory=set)

    def require(self, names: list[str]) -> None:
        for name in names:
            if name not in self.passed or name in self.not_passed:
                self.record(name, "missing", f"required test did not pass: {name}")

    def record(self, node: str, outcome: str, detail: str) -> None:
        test = node.rsplit("::", 1)[-1].split("[", 1)[0]
        (self.passed if outcome == "passed" else self.not_passed).add(test)
        match = re.search(r"test_step_(\d+)_", node)
        if not match:
            return
        messages = self.steps.setdefault(int(match[1]), [])
        if outcome != "passed":
            messages.append(f"{outcome}: {detail}")


_evidence = Evidence()


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if report.when == "call" and report.outcome == "passed" and not hasattr(report, "wasxfail"):
        _passed_nodes.add(report.nodeid)
    if report.when == "call" or report.outcome != "passed":
        detail = str(report.longrepr).splitlines()[-1] if report.longrepr else ""
        outcome = "xfail" if hasattr(report, "wasxfail") else report.outcome
        _evidence.record(report.nodeid, outcome, detail)


def pytest_sessionstart(session: pytest.Session) -> None:
    global _evidence
    _evidence = Evidence()
    _required_nodes.clear()
    _passed_nodes.clear()


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    _required_nodes.update(item.nodeid for item in items)


_required_nodes: set[str] = set()
_passed_nodes: set[str] = set()


@pytest.hookimpl(optionalhook=True)
def pytest_testnodedown(node: Any, error: object) -> None:
    # xdist's controller receives pass reports, but only workers collect the pre-selection inventory.
    if error is None:
        _required_nodes.update(node.workeroutput["kyvvu_collected"])


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    # Only the controller may write evidence for a distributed suite.
    if hasattr(session.config, "workeroutput"):
        session.config.workeroutput["kyvvu_collected"] = sorted(_required_nodes)
        return
    destination = os.environ.get("KYVVU_STATUS_REPORT")
    inventory = os.environ.get("KYVVU_STATUS_INVENTORY")
    if inventory:
        _evidence.require(json.loads(inventory))
    native = os.environ.get("KYVVU_NATIVE_REPORT")
    if native:
        Path(native).write_text(json.dumps({"collected": sorted(_required_nodes),
                                          "missing": sorted(_required_nodes - _passed_nodes)}))
    if destination:
        Path(destination).write_text(json.dumps(_evidence.steps))


def clean_environment() -> dict[str, str]:
    """Child suites receive no inherited pytest selectors or parent reports."""
    return {key: value for key, value in os.environ.items()
            if not key.startswith(("PYTEST_", "KYVVU_STATUS_", "KYVVU_NATIVE_", "KYVVU_CONFORMANCE_"))}


def required_tests() -> list[str]:
    # Inventory must remain readable even when a candidate engine cannot import.
    methods: set[str] = set()
    for module, name in (("suite.py", "IntegrationTests"), ("verification.py", "VerificationTests")):
        tree = ast.parse(Path(__file__).with_name(module).read_text())
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and cls.name == name:
                methods.update(method.name for method in cls.body
                               if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef))
                               and method.name.startswith("test_step_"))
    return sorted(methods)
