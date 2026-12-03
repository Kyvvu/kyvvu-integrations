#!/usr/bin/env python3
"""Scan a publication tree without dependencies. Copy together with public-content.json."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def patterns(config: dict[str, list[str]]) -> list[re.Pattern[str]]:
    rules = [
        r'Kyvvu/(?:platform|issues)(?:\b|/)',
        # The exact OpenTelemetry symbol is code, not a DNS name.
        r'(?<![a-z0-9_.-])(?!(?-i:trace\.SpanKind\.INTERNAL)(?![a-z0-9_.-]))(?:[a-z0-9-]+\.)+internal\b',
        r'\bmail-test\.kyvvu\.com\b',
        r'\b(?:[a-z0-9-]+\.)*(?:(?:platform-)?(?:dev|stage)|staging)\.kyvvu\.com\b',
        r'(?<![a-z0-9-])\d{12}(?![a-z0-9-])',
    ]
    # Bare tracker numbers have no public destination. Numeric HTML entities,
    # hex colours containing letters and the PKCS credential format are not trackers.
    # Fully qualified third-party issue/PR URLs remain allowed by the
    # repository rules below; they do not exempt other references on a line.
    # Integrations is published with fresh history: its old tracker URLs also
    # have no public destination, even though its repository URL is public.
    rules += [
        r'\b(?:private |Kyvvu )platform (?:repo(?:sitory)?|monorepo)\b',
        r'(?<!&)#\d+\b(?![-\w])',
        r'github\.com/Kyvvu/kyvvu-integrations/(?:issues|pull)/\d+\b',
    ]
    rules += [re.escape(name) for name in config['customer_names'] + config['private_repositories']]
    allowed = '|'.join(re.escape(name) for name in config['public_repositories'])
    rules.append(r'(?:github\.com[/:])Kyvvu/(?!(?:' + allowed + r')(?:\.git)?(?![a-z0-9_.-]))[a-z0-9_.-]+')
    return [re.compile(rule, re.IGNORECASE) for rule in rules]


# Rule 1 is the .internal hostname rule. Vendored specifications use RFC 6762
# style .internal hosts as documentation examples and must stay byte-identical,
# so only that rule is skipped under the configured vendored paths.
INTERNAL_HOST_RULE = 1


def applicable(rules: list[re.Pattern[str]], relative: Path, vendored: list[str]) -> list[re.Pattern[str]]:
    if any(relative.as_posix().startswith(prefix) for prefix in vendored):
        return [rule for index, rule in enumerate(rules) if index != INTERNAL_HOST_RULE]
    return rules


def engine_source_line(line: str, relative: Path, pin: str) -> str:
    """Allow only the pinned engine dependency URL; this exception is removed at G3."""
    if relative.as_posix() not in {'pyproject.toml', 'uv.lock'} or not re.fullmatch(r'[0-9a-f]{40}', pin):
        return line
    url = 'https://github.com/Kyvvu/' + 'platform'
    if relative.name == 'pyproject.toml':
        declaration = f'kyvvu-engine = {{ git = "{url}", subdirectory = "kyvvu-engine", rev = "{pin}" }}'
        return line.replace(declaration, 'kyvvu-engine = "pinned source"', 1)
    source = url + '?subdirectory=kyvvu-engine&rev=' + pin
    return line.replace('"' + source + '#' + pin + '"', '"pinned source"').replace(
        '"' + source + '"', '"pinned source"')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tree', type=Path)
    parser.add_argument('--config', type=Path, default=Path(__file__).with_name('public-content.json'))
    args = parser.parse_args()
    config = json.loads(args.config.read_text())
    rules = patterns(config)
    vendored = config.get('vendored_spec_paths', [])
    if not args.tree.is_dir():
        parser.error('tree must be a directory')
    failures = 0
    for path in sorted(args.tree.rglob('*')):
        if any(part in {'.git', '.venv', '.agents', '.aws', '.codex', '__pycache__',
                        '.pytest_cache', '.mypy_cache', '.ruff_cache', 'build', 'dist'}
               or part.endswith('.egg-info') for part in path.relative_to(args.tree).parts) or not path.is_file():
            continue
        data = path.read_bytes()
        if b'\0' in data:
            continue
        active = applicable(rules, path.relative_to(args.tree), vendored)
        for number, line in enumerate(data.decode('utf-8', errors='replace').splitlines(), 1):
            line = engine_source_line(line, path.relative_to(args.tree), config.get('engine_source_revision', ''))
            # Only the exact PKCS credential format is exempt, not arbitrary numbers.
            line = re.sub(r'\bPKCS[#]12\b', 'PKCS credential format', line, flags=re.IGNORECASE)
            if any(rule.search(line) for rule in active):
                # Report location only: never copy potential secret values to logs.
                print(f'{path.relative_to(args.tree)}:{number}: private content')
                failures += 1
    return int(bool(failures))


if __name__ == '__main__':
    raise SystemExit(main())
