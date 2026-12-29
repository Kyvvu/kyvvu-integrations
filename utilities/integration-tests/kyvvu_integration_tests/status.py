"""Compute statuses from pytest evidence and publish one reproducible table."""
from __future__ import annotations

import argparse
from datetime import UTC, date, datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

from importlib.metadata import version

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.engine_baseline import install_baseline
from kyvvu_integration_tests.reporting import clean_environment, required_tests
from kyvvu_integration_tests.status_report import (
    Result,
    compare,
    render,
    render_conformance,
    status,
    validate_certification,
)

__all__ = [
    "Result",
    "compare",
    "render",
    "render_conformance",
    "status",
    "validate_certification",
    "evaluate",
    "discover",
    "update_pages",
    "write_evidence",
]


def write_evidence(path: Path, results: list[Result], checked: date) -> None:
    path.write_text(json.dumps({
        "schema": 1,
        "checked": checked.isoformat(),
        "integrations": [{
            "name": item.name,
            "engine": item.engine,
            "steps": {str(step): messages for step, messages in sorted(item.steps.items())},
            "conformance": item.conformance,
        } for item in results],
    }, indent=2) + "\n")


def check_folder(package: Path, kind: str) -> None:
    expected = {"framework": "frameworks", "harness": "harnesses"}
    if kind not in expected or package.parent.name != expected[kind]:
        raise ValueError(f"step 1: {package}: kind {kind!r} belongs in {expected.get(kind, 'a declared kind folder')}/")


def discover(root: Path) -> list[Path]:
    packages = []
    ignored = {
        ".git", ".venv", ".agents", ".codex", ".aws", "__pycache__",
        ".pytest_cache", ".mypy_cache", ".ruff_cache", "build", "dist",
    }
    for directory, children, files in os.walk(root):
        current = Path(directory)
        children[:] = [name for name in children if name not in ignored
                       and current / name != root / "utilities/skeletons"]
        if "integration.yaml" not in files:
            continue
        if len(current.relative_to(root).parts) != 2:
            raise ValueError(f"step 1: {current}: integration packages belong in frameworks/ or harnesses/")
        packages.append(current)
    return sorted(packages)


def evaluate(package: Path, engine: str, parallel: bool = False) -> Result:
    metadata = read_yaml(package / "integration.yaml")
    check_folder(package, metadata["kind"])
    with tempfile.TemporaryDirectory(prefix="ks") as temporary:
        report = Path(temporary) / "evidence.json"
        conformance_report = Path(temporary) / "conformance.json"
        conformance: dict[str, str] = {}
        env = {**clean_environment(), "KYVVU_STATUS_INVENTORY": json.dumps(required_tests()),
               "KYVVU_STATUS_REPORT": str(report), "KYVVU_STATUS_PACKAGE": str(package),
               "KYVVU_CONFORMANCE_REPORT": str(conformance_report)}
        contract = package / "tests/test_factory_contract.py"
        steps: dict[int, list[str]] = {}
        if contract.is_file():
            runner = package / "tests/_status_verification.py"
            if runner.exists():
                raise ValueError(f"Refusing to overwrite {runner}")
            runner.write_text(Path(__file__).with_name("verification_runner.py").read_text())
            # Only distribute the outer steps. Native tests have their own process and inventory.
            workers = ["-n", "auto", "--maxprocesses", "4"] if parallel else []
            try:
                outcome = subprocess.run(  # noqa: S603 - fixed pytest argv; package is discovered locally
                    [sys.executable, "-m", "pytest", str(runner), *workers,
                     "--import-mode=importlib", "-o", "addopts=", "-q", "-p", "kyvvu_integration_tests.reporting",
                     "--basetemp=" + str(Path(temporary) / "tests")], cwd=package, env=env, check=False,
                )
            finally:
                runner.unlink()
            if report.is_file():
                steps = {int(key): value for key, value in json.loads(report.read_text()).items()}
            if outcome.returncode not in {0, 5} and not any(steps.values()):
                steps.setdefault(1, []).append("suite could not complete; see pytest output")
        if conformance_report.is_file():
            conformance = json.loads(conformance_report.read_text())
    return Result(metadata["name"], metadata["kind"], metadata["certified"], engine, steps, conformance,
                  display_name=metadata.get(metadata["kind"], metadata["name"]))


def update_pages(package: Path, result: Result) -> None:
    start, end = "<!-- BEGIN GENERATED STATUS -->", "<!-- END GENERATED STATUS -->"
    block = f"{start}\nStatus: **{status(result)}** ([suite results](../../../STATUS.md)).\n{end}"
    for relative in ("README.md", "docs/index.md"):
        page = package / relative
        if not page.is_file():
            continue
        content = page.read_text()
        link = ("https://github.com/Kyvvu/kyvvu-integrations/blob/main/STATUS.md"
                if relative == "README.md" else "../../../STATUS.md")
        replacement = block.replace("../../../STATUS.md", link)
        if start in content and end in content:
            before, _, remaining = content.partition(start)
            _, _, after = remaining.partition(end)
            content = before + replacement + after
        else:
            title, newline, body = content.partition("\n")
            content = title + newline + "\n" + replacement + "\n" + body
        page.write_text(content)


def _inputs() -> tuple[argparse.Namespace, list[Path]]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path.cwd())
    parser.add_argument("--candidate", action="store_true", help="Evaluate the installed candidate separately")
    parser.add_argument("--parallel", action="store_true", help="Distribute verification steps with pytest-xdist")
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--regressions", type=Path)
    parser.add_argument("--evidence", type=Path, help="Write the trusted status evidence sidecar")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--conformance-output", type=Path)
    parser.add_argument("--no-update-pages", action="store_true")
    parser.add_argument("--allow-certification-loss", action="store_true",
                        help="Report scheduled regressions without rejecting an existing certification flag")
    args = parser.parse_args()
    args.root = args.root.resolve()
    packages = discover(args.root)
    if not packages:
        parser.error("no integrations found")
    current = args.root / "STATUS.md"
    conformance = args.root / "CONFORMANCE.md"
    args.output = args.output or current
    args.conformance_output = args.conformance_output or conformance
    if args.candidate:
        if not args.no_update_pages:
            parser.error("--candidate requires --no-update-pages and separate output paths")
        reports = {args.output.resolve(), args.conformance_output.resolve()}
        if len(reports) != 2 or reports.intersection({current.resolve(), conformance.resolve()}):
            parser.error("--candidate requires separate output paths")
    return args, packages


def _write_reports(args: argparse.Namespace, evaluations: dict[Path, Result], previous: str) -> None:
    checked = datetime.now(UTC).date()
    results = list(evaluations.values())
    if args.evidence:
        write_evidence(args.evidence, results, checked)
    args.output.write_text(render(results, checked))
    args.conformance_output.write_text(render_conformance(results))
    for package, result in evaluations.items():
        if not args.no_update_pages:
            update_pages(package, result)
        print(f"{result.name}: {status(result)}" + ("\n  " + "\n  ".join(result.failures) if result.failures else ""))
    if args.regressions:
        args.regressions.write_text(json.dumps(compare(previous, results), indent=2) + "\n")
    if not args.allow_certification_loss:
        validate_certification(results)


def main() -> None:
    args, packages = _inputs()
    previous = args.previous.read_text() if args.previous and args.previous.is_file() else ""
    # Finish each package before replacing its engine in the shared environment.
    evaluations = {}
    for package in packages:
        engine = version("kyvvu-engine") if args.candidate else install_baseline(args.root, package)
        evaluations[package] = evaluate(package, engine, args.parallel)
    _write_reports(args, evaluations, previous)


if __name__ == "__main__":
    main()
