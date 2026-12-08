#!/usr/bin/env python3
"""Reject retired public integration names, preserving release and upstream names."""
from __future__ import annotations

import os
from pathlib import Path
import re

# Explicit exceptions: historical migration notes; publisher keys and release tags;
# version metadata; and third-party product names. None exempts a whole source file.
RELEASE_NAMES = (r'\bSDK_VERSION\b', r'\bsdk-v\{version\}', r'\bsdk-v[0-9][\w.+-]*')
# ACS load-trigger values are a pinned upstream wire protocol, not engine imports.
ACS_LOAD_SCHEMA = Path('harnesses/kyvvu-acs/kyvvu_acs/acs/schema_data/hooks/skill-load.json')
UPSTREAM_NAMES = (r'OpenAI Agents SDK', r'Claude Agent SDK', r'Claude SDK', r'Anthropic SDK')
RETIRED = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    r'\bagent_' + r'decision\b',
    r'(?<![\w.-])agents' + r'/',
    r'skeletons/' + r'agent\b',
    r'\bkind[\'\"]?\s*[=:]\s*[\'\"]?agent\b',
    r'^[\'\"]?agent[\'\"]?\s*:',
    r'\bkind[\'\"]?\s*[=:]\s*[\'\"](?:host|library)[\'\"]',
    r'\bagent\s+integrations?\b',
    r'behav' + r'iour',
    r'__' + r'host__',
    r'Python\s+decorators\b',
    r'(?<![\w-])(?-i:S' + r'DK)(?![\w-])',
))
IGNORED = {'.git', '.venv', '.agents', '.aws', '.codex', '__pycache__',
           '.pytest_cache', '.mypy_cache', '.ruff_cache', 'build', 'dist', 'node_modules'}


def violations(path: Path, text: str) -> list[int]:
    if path.name == 'CHANGELOG.md':
        return []
    failures = []
    for number, line in enumerate(text.splitlines(), 1):
        for pattern in RELEASE_NAMES + UPSTREAM_NAMES:
            line = re.sub(pattern, '', line)
        if path == Path('harnesses/kyvvu-claude/tests/test_native_approval_settings.py'):
            # Claude plugin agents are upstream artifacts, not repository packages.
            line = line.replace('agents' + '/change.md', 'plugin artifact')
        if path == ACS_LOAD_SCHEMA:
            for quote in ('\"', "'"):
                line = line.replace(quote + 'agent_' + 'decision' + quote, quote + 'upstream trigger' + quote)
        if path.as_posix() == 'scripts/check-versions.py':
            line = line.replace("'kyvvu': 'S" + "DK'", "'kyvvu': 'release'")
        if path.as_posix() == 'package-publishers.json':
            line = re.sub(r'"sdk"\s*:', '"release":', line)
        if any(pattern.search(line) for pattern in RETIRED):
            failures.append(number)
    return failures


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    failures: list[str] = []
    for directory, folders, files in os.walk(root):
        folders[:] = sorted(folder for folder in folders
                            if folder not in IGNORED and not folder.endswith('.egg-info'))
        for name in sorted(files):
            if name in IGNORED:
                continue
            path = Path(directory) / name
            data = path.read_bytes()
            if b'\0' not in data:
                relative = path.relative_to(root)
                failures.extend(f'{relative}:{number}: retired integration name'
                                for number in violations(relative, data.decode('utf-8', errors='replace')))
    print('\n'.join(failures) if failures else 'Public integration names checked')
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
