"""Claude Code Safety and the mapper share one definition of a secret file (#987).

The mapper classifies a file as a secret when a tool reads it, which arms the
taint policies. Claude Code Safety's "No network command naming a secret file"
looks for a secret file in the command itself. Both must treat the same files
as secrets, so the policy carries the mapper's definition -- three RE2
fragments -- verbatim, and this fails as soon as one side changes without the
other. The manifest is read as it ships, from kyvvu-baseline.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import yaml
from kyvvu_claude import bundled_manifest_path

from kyvvu_claude import mapper

NAMING_POLICY = "No network command naming a secret file"


def _patterns(node: Any) -> Iterator[str]:
    """Every ``field_matches_regex`` pattern under *node*, however deeply nested."""
    if isinstance(node, dict):
        if node.get("rule_type") == "field_matches_regex":
            yield node["params"]["pattern"]
        for value in node.values():
            yield from _patterns(value)
    elif isinstance(node, list):
        for value in node:
            yield from _patterns(value)


def test_the_naming_policy_carries_the_mappers_definition_of_a_secret_file() -> None:
    manifest = yaml.safe_load(bundled_manifest_path().read_text())
    [policy] = [p for p in manifest["policies"] if p["name"] == NAMING_POLICY]
    patterns = list(_patterns(policy))

    definition = {
        "_SECRET_FILE": mapper._SECRET_FILE,
        "_ENV_FILE": mapper._ENV_FILE,
        "_ENV_TEMPLATE": mapper._ENV_TEMPLATE,
    }
    missing = [
        f"{name} = {fragment!r}"
        for name, fragment in definition.items()
        if not any(fragment in pattern for pattern in patterns)
    ]

    assert missing == [], (
        f"{NAMING_POLICY!r} no longer carries the mapper's definition of a secret "
        "file verbatim, so the two can disagree about which files are secrets. "
        "Missing from its patterns:\n" + "\n".join(missing)
    )
