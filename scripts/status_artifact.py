"""Treat a downloaded run as data. The trusted checkout determines every path."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
from typing import Any, NamedTuple

import yaml


METADATA = 'status-metadata.json'
REGRESSIONS = 'status-regressions.json'
CANDIDATE = 'prerelease-regressions.json'
NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}')
VERSION = re.compile(r'\d+(?:\.\d+)*(?:(?:a|b|rc)\d+)?(?:\.post\d+)?(?:\.dev\d+)?(?:\+[a-z0-9.]+)?', re.ASCII)
BADGE = re.compile(
    r'<!-- BEGIN GENERATED STATUS -->\nStatus: \*\*(verified|contributed|certified)\*\* '
    r'\(\[suite results\]\((?:https://github\.com/Kyvvu/kyvvu-integrations/blob/main/|\.\./\.\./\.\./)STATUS\.md\)\)\.'
    r'\n<!-- END GENERATED STATUS -->'
)


class Artifact(NamedTuple):
    changes: dict[str, str]
    reports: list[tuple[str, list[tuple[str, str]]]]


class Package(NamedTuple):
    path: Path
    label: str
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
    display = data.get(data['kind'], name)
    label = f'{display} (`{name}`)' if display else name
    return name, Package(manifest.parent, label, data.get('certified') is True)


def packages(repo: Path) -> dict[str, Package]:
    result = {}
    for kind in ('frameworks', 'harnesses'):
        base = repo / kind
        if base.is_symlink():
            raise ValueError('Unsafe package directory')
        for package in base.glob('*'):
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


def check_version(value: Any) -> None:
    if not isinstance(value, str) or len(value) > 64 or not VERSION.fullmatch(value):
        raise ValueError('Invalid engine version')


def metadata(path: Path) -> dict[str, Any]:
    data = json.loads(read(path, 4096), object_pairs_hook=unique_object)
    fields = {'schema', 'release_engine', 'prerelease_available', 'prerelease_engine'}
    if (not isinstance(data, dict) or set(data) != fields
            or type(data['schema']) is not int or data['schema'] != 1
            or type(data['prerelease_available']) is not bool):
        raise ValueError('Invalid status metadata')
    check_version(data['release_engine'])
    if data['prerelease_available']:
        check_version(data['prerelease_engine'])
    elif data['prerelease_engine'] is not None:
        raise ValueError('Unexpected prerelease')
    return data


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


def page_names(repo: Path, known: dict[str, Package], candidate: bool) -> set[str]:
    pages = {'STATUS.md', 'CONFORMANCE.md'}
    if candidate:
        pages.update({'STATUS-PRERELEASE.md', 'CONFORMANCE-PRERELEASE.md'})
    for package, _, _ in known.values():
        if (package / 'docs').is_symlink():
            raise ValueError('Unsafe documentation directory')
        for page in (package / 'README.md', package / 'docs/index.md'):
            if os.path.lexists(page):
                pages.add(page.relative_to(repo).as_posix())
    return pages


def check_badge(old: str, new: str, certified: bool) -> None:
    # Package text, links and layout must be byte-identical outside the status word.
    marker = BADGE.search(old)
    labels = {'verified', 'contributed'}
    if certified:
        labels.add('certified')
    if marker is None or new not in {
        old[:marker.start(1)] + word + old[marker.end(1):] for word in labels
    }:
        raise ValueError('Unexpected package page edit')


def check_report(name: str, text: str, allowed_labels: set[str]) -> None:
    status = name.startswith('STATUS')
    if not text.startswith('# Integration status\n' if status else '# Framework and harness conformance results\n'):
        raise ValueError('Unexpected report format')
    if status:
        for row in text.splitlines():
            fields = [cell.strip() for cell in row.split('|', 4)]
            if len(fields) == 5 and fields[3] == 'certified' and fields[1] not in allowed_labels:
                raise ValueError('Unapproved certification')


def changed_pages(repo: Path, saved: Path, pages: set[str], known: dict[str, Package]) -> dict[str, str]:
    certified = {p.path: p.label for p in known.values() if p.certified}
    changes = {}
    for relative in sorted(pages):
        target = repo / relative
        old = read(target) if os.path.lexists(target) else ''
        new = read(saved / relative)
        if new == old:
            continue
        if '/' in relative:
            check_badge(old, new, repo.joinpath(*Path(relative).parts[:2]) in certified)
        else:
            check_report(relative, new, set(certified.values()))
        changes[relative] = new
    return changes


def load(repo: Path, saved: Path) -> Artifact:
    for folder in (repo, saved):
        if not folder.is_dir() or folder.resolve() != folder.absolute():
            raise ValueError('Expected real directories')
    if saved.resolve().is_relative_to(repo.resolve()) or repo.resolve().is_relative_to(saved.resolve()):
        raise ValueError('Artifact must reside outside the checkout')
    known = packages(repo)
    info = metadata(saved / METADATA)
    candidate = info['prerelease_available']
    pages = page_names(repo, known, candidate)
    sources = {REGRESSIONS: info['release_engine']}
    if candidate:
        sources[CANDIDATE] = info['prerelease_engine']
    validate_tree(saved, pages | {METADATA, *sources})
    reports = [(version, regressions(json.loads(read(saved / name)), known)) for name, version in sources.items()]
    return Artifact(changed_pages(repo, saved, pages, known), reports)
