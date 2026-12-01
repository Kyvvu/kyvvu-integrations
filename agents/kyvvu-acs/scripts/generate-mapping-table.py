#!/usr/bin/env python3
# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Generate the per-rule ACS→AAG mapping table from ``acs.template.yaml``.

The docs page's "How ACS events map to AAG" table is generated from the bundled
template, not hand-maintained, so it cannot drift from the rules the Guardian
actually runs. The table is written between two HTML comment markers in
``docs/integrations/acs.md``.

    python kyvvu-acs/scripts/generate-mapping-table.py            # rewrite the table
    python kyvvu-acs/scripts/generate-mapping-table.py --check    # fail if stale

A test runs ``--check`` so a template change that is not reflected in the docs
fails CI.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

import yaml

_PACKAGE_ROOT = Path(__file__).resolve().parents[1]
_TEMPLATE = _PACKAGE_ROOT / "kyvvu_acs" / "templates" / "acs.template.yaml"
# The docs page lives in the repo-level docs/ tree.
_DOCS = _PACKAGE_ROOT / "docs/guide.md"

_BEGIN = "<!-- BEGIN GENERATED MAPPING TABLE -->"
_END = "<!-- END GENERATED MAPPING TABLE -->"


def _match_summary(match: dict[str, Any]) -> str:
    """A one-line human summary of a rule's match block."""
    if not match:
        return "(catch-all)"
    parts = [f"`{key}` = `{value}`" for key, value in match.items()]
    return ", ".join(parts)


def _behavior_summary(behavior: dict[str, Any]) -> str:
    """A one-line summary of a rule's resulting AAG kind + verb."""
    kind = behavior.get("kind", "")
    verb = behavior.get("verb")
    return f"`{kind}`" + (f" `{verb}`" if verb else "")


def build_table() -> str:
    """Build the Markdown mapping table from the template's rules."""
    data = yaml.safe_load(_TEMPLATE.read_text(encoding="utf-8"))
    rows = [
        "| Rule | Matches when | AAG behaviour |",
        "|---|---|---|",
    ]
    for rule in data.get("rules", []):
        rule_id = rule.get("id", "")
        rows.append(
            f"| `{rule_id}` | {_match_summary(rule.get('match', {}))} "
            f"| {_behavior_summary(rule.get('behavior', {}))} |"
        )
    return "\n".join(rows)


def render_block() -> str:
    """The full generated block, including its markers."""
    return f"{_BEGIN}\n\n{build_table()}\n\n{_END}"


def _replace_block(text: str, block: str) -> str:
    """Replace the content between the markers (markers must already be present)."""
    start = text.index(_BEGIN)
    end = text.index(_END) + len(_END)
    return text[:start] + block + text[end:]


def main(argv: list[str] | None = None) -> int:
    """Rewrite or check the generated table. Returns the process exit code."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail if the docs table is stale.")
    args = parser.parse_args(argv)

    text = _DOCS.read_text(encoding="utf-8")
    if _BEGIN not in text or _END not in text:
        print(f"ERROR: {_DOCS} is missing the generated-table markers.", file=sys.stderr)
        return 1
    updated = _replace_block(text, render_block())

    if args.check:
        if updated != text:
            print("ERROR: the ACS mapping table in the docs is stale. Run "
                  "scripts/generate-mapping-table.py.", file=sys.stderr)
            return 1
        return 0

    _DOCS.write_text(updated, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
