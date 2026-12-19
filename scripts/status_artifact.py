"""Treat a downloaded run as data. The trusted checkout determines every path."""
from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
import re
import stat
import sys
from typing import Any, NamedTuple

import yaml

# Both consumers run with -I. Import only the shared stdlib renderer from the
# trusted checkout, never from downloaded artifacts or installed integrations.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'utilities/integration-tests'))
from kyvvu_integration_tests import status_report as report  # noqa: E402


EVIDENCE = 'status-evidence.json'
CANDIDATE_EVIDENCE = 'status-prerelease-evidence.json'
REGRESSIONS = 'status-regressions.json'
CANDIDATE = 'prerelease-regressions.json'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}')
VERSION = re.compile(
    r'\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?(?:\+[a-z0-9.]+)?', re.ASCII,
)
UNRELEASED = re.compile(r'^[0-9a-f]{40} \(unreleased\)$')
BADGE = re.compile(
    r'<!-- BEGIN GENERATED STATUS -->\nStatus: \*\*(verified|contributed|certified)\*\* '
    r'\(\[suite results\]\((?:https://github\.com/Kyvvu/kyvvu-integrations/blob/main/|\.\./\.\./\.\./)STATUS\.md\)\)\.'
    r'\n<!-- END GENERATED STATUS -->'
)
CASE = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*\.yaml')
STEP = re.compile(r'[1-9]|1[0-7]')
UNSAFE = re.compile(
    r'[@<>#&*|!\x60\\~]|\]\s*[\[(]|://|\bwww\.|\b(?:certified|verified|contributed)\b',
    re.IGNORECASE,
)


class Artifact(NamedTuple):
    changes: dict[str, str]
    reports: list[tuple[str, list[tuple[str, str]]]]


class Package(NamedTuple):
    path: Path
    kind: str
    display_name: str
    certified: bool


def read(path: Path, limit: int = 1024 * 1024) -> str:
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as handle:
        info = os.fstat(handle.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > limit:
            raise ValueError('Expected a bounded, regular file')
        data = handle.read(limit + 1)
    if not data.strip() or b'\x00' in data or len(data) > limit:
        raise ValueError('Invalid status content')
    return data.decode('utf-8')


def read_package(manifest: Path) -> tuple[str, Package]:
    data = yaml.safe_load(read(manifest))
    name = data.get('name') if isinstance(data, dict) else None
    if not NAME.fullmatch(manifest.parent.name) or not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError('Invalid integration name')
    kind = data.get('kind')
    if {'framework': 'frameworks', 'harness': 'harnesses'}.get(kind) != manifest.parent.parent.name:
        raise ValueError('Invalid integration kind')
    display = data.get(kind, name)
    if not isinstance(display, str) or type(data.get('certified')) is not bool:
        raise ValueError('Invalid integration metadata')
    return name, Package(manifest.parent, kind, display, data['certified'])


def packages(repo: Path) -> dict[str, Package]:
    result = {}
    for kind in ('frameworks', 'harnesses'):
        base = repo / kind
        if base.is_symlink():
            raise ValueError('Unsafe package directory')
        for package in sorted(base.glob('*')):
            if package.is_symlink():
                raise ValueError('Unsafe package')
            manifest = package / 'integration.yaml'
            if not os.path.lexists(manifest):
                continue
            name, info = read_package(manifest)
            if name in result:
                raise ValueError('Ambiguous integration name')
            result[name] = info
    return result


def unique_object(items: list[tuple[str, Any]]) -> dict[str, Any]:
    if len(dict(items)) != len(items):
        raise ValueError('Duplicate metadata key')
    return dict(items)


def check_version(value: Any) -> str:
    if isinstance(value, str) and len(value) <= 64 and (VERSION.fullmatch(value) or UNRELEASED.fullmatch(value)):
        return value
    raise ValueError('Invalid engine version')


def check_text(value: Any) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 32000 or not value.isprintable() or UNSAFE.search(value):
        raise ValueError('Expected bounded plain-text diagnostics')
    return value


def check_steps(raw: Any) -> dict[int, list[str]]:
    if not isinstance(raw, dict):
        raise ValueError('Invalid steps')
    steps: dict[int, list[str]] = {}
    for key, messages in raw.items():
        if not STEP.fullmatch(key) or not isinstance(messages, list) or len(messages) > 32:
            raise ValueError('Invalid step evidence')
        steps[int(key)] = [check_text(item) for item in messages]
    return steps


def check_outcome(value: Any) -> str:
    # A host that stops on a block must cite its contract. Never introduce
    # new URLs from an untrusted run, even inside otherwise valid evidence.
    text = value
    if isinstance(value, str) and value.startswith('passed; blocked '):
        prefix, separator, url = value.rpartition('; host contract: ')
        contracts = Path(report.__file__).with_name('host_contracts.md')
        if not separator or url not in re.findall(r'\]\((https://[^\s)]+)\)', read(contracts)):
            raise ValueError('Expected a documented host contract')
        text = prefix
    outcome = check_text(text)
    if outcome != 'passed' and not outcome.startswith(('passed; blocked ', 'not applicable: ', 'failed: ')):
        raise ValueError('Invalid conformance outcome')
    return value


def check_conformance(raw: Any) -> dict[str, str]:
    if not isinstance(raw, dict) or len(raw) > 512:
        raise ValueError('Invalid conformance')
    result = {}
    for key, value in raw.items():
        if len(key) > 200 or not CASE.fullmatch(key):
            raise ValueError('Invalid conformance case')
        result[key] = check_outcome(value)
    return result


def parse_result(entry: Any, name: str, package: Package) -> report.Result:
    if (not isinstance(entry, dict) or set(entry) != {'name', 'engine', 'steps', 'conformance'}
            or entry['name'] != name):
        raise ValueError('Invalid integration evidence or checkout order')
    return report.Result(name, package.kind, package.certified, check_version(entry['engine']),
                         check_steps(entry['steps']), check_conformance(entry['conformance']),
                         display_name=package.display_name)


def parse_evidence(path: Path, known: dict[str, Package]) -> tuple[date, list[report.Result]]:
    data = json.loads(read(path, 2 * 1024 * 1024), object_pairs_hook=unique_object)
    if (not isinstance(data, dict) or set(data) != {'schema', 'checked', 'integrations'}
            or type(data['schema']) is not int or data['schema'] != 1):
        raise ValueError('Invalid status evidence')
    if not isinstance(data['checked'], str) or date.fromisoformat(data['checked']).isoformat() != data['checked']:
        raise ValueError('Invalid checked date')
    entries = data['integrations']
    if not known or not isinstance(entries, list) or len(entries) != len(known):
        raise ValueError('Integration inventory mismatch')
    # discover() sorts package paths. A harness can precede a framework
    # alphabetically by name but must still appear after every framework.
    results = [parse_result(entry, name, package)
               for entry, (name, package) in zip(entries, known.items(), strict=True)]
    return date.fromisoformat(data['checked']), results


def check_failure(reason: Any) -> None:
    if (not isinstance(reason, str) or len(reason) > 32000
            or not re.match(r'step (?:[1-9]|1[0-7]): \S', reason) or '\0' in reason):
        raise ValueError('Invalid failing step')


def regressions(entries: Any, known: dict[str, Package]) -> list[tuple[str, str]]:
    if not isinstance(entries, list):
        raise ValueError('Expected a regression list')
    seen = set()
    checked = []
    for entry in entries:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            raise ValueError('Invalid regression')
        name, reason = entry
        if not isinstance(name, str) or name not in known or name in seen:
            raise ValueError('Invalid integration')
        check_failure(reason)
        seen.add(name)
        checked.append((name, reason))
    return checked


def validate_tree(folder: Path, expected: set[str]) -> None:
    """Reject unexpected files and directories without descending into them."""
    names = {path.name for path in folder.iterdir()}
    if names != {path.partition('/')[0] for path in expected}:
        raise ValueError('Unexpected or missing status files')
    for name in names:
        path = folder / name
        mode = path.lstat().st_mode
        if name in expected:
            if not stat.S_ISREG(mode):
                raise ValueError('Expected regular file')
        elif not stat.S_ISDIR(mode):
            raise ValueError('Expected real directory')
        else:
            validate_tree(path, {p.split('/', 1)[1] for p in expected if p.startswith(name + '/')})


def package_pages(repo: Path, known: dict[str, Package]) -> dict[str, str]:
    pages = {}
    for name, info in known.items():
        if (info.path / 'docs').is_symlink():
            raise ValueError('Unsafe documentation directory')
        for page in (info.path / 'README.md', info.path / 'docs/index.md'):
            if os.path.lexists(page):
                pages[page.relative_to(repo).as_posix()] = name
    return pages


def badge(old: str, expected: str) -> str:
    marker = BADGE.search(old)
    if marker is None:
        raise ValueError('Missing checkout status block')
    return old[:marker.start(1)] + expected + old[marker.end(1):]


def track(repo: Path, saved: Path, known: dict[str, Package], previous: str,
          evidence: str, failures: str, suffix: str) -> Artifact:
    checked, results = parse_evidence(saved / evidence, known)
    pages = {
        f'STATUS{suffix}.md': report.render(results, checked),
        f'CONFORMANCE{suffix}.md': report.render_conformance(results),
    }
    if not suffix:
        labels = {item.name: report.status(item) for item in results}
        for path, name in package_pages(repo, known).items():
            pages[path] = badge(read(repo / path), labels[name])
    expected = report.compare(previous, results)
    if regressions(json.loads(read(saved / failures)), known) != expected:
        raise ValueError('Regression list does not match the two reports')
    engines = {item.name: item.engine for item in results}
    return Artifact(pages, [(engines[name], [(name, reason)]) for name, reason in expected])


def check_roots(repo: Path, saved: Path) -> None:
    for folder in (repo, saved):
        if not folder.is_dir() or folder.resolve() != folder.absolute():
            raise ValueError('Expected real directories')
    if saved.resolve().is_relative_to(repo.resolve()) or repo.resolve().is_relative_to(saved.resolve()):
        raise ValueError('Artifact must reside outside the checkout')


def load(repo: Path, saved: Path) -> Artifact:
    check_roots(repo, saved)
    known = packages(repo)
    packages_by_page = package_pages(repo, known)
    expected = {EVIDENCE, REGRESSIONS, 'STATUS.md', 'CONFORMANCE.md', *packages_by_page}
    candidate = os.path.lexists(saved / CANDIDATE_EVIDENCE)
    if candidate:
        expected.update({CANDIDATE_EVIDENCE, CANDIDATE, 'STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md'})
    validate_tree(saved, expected)
    previous = read(repo / 'STATUS.md') if os.path.lexists(repo / 'STATUS.md') else ''
    pages, reports = track(repo, saved, known, previous, EVIDENCE, REGRESSIONS, '')
    if candidate:
        extra, issues = track(repo, saved, known, pages['STATUS.md'], CANDIDATE_EVIDENCE, CANDIDATE, '-PRERELEASE')
        pages.update(extra)
        reports.extend(issues)
    changes = {}
    for name, text in sorted(pages.items()):
        if read(saved / name) != text:
            raise ValueError('Report does not match trusted rendering')
        if not os.path.lexists(repo / name) or read(repo / name) != text:
            changes[name] = text
    return Artifact(changes, reports)
