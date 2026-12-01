"""Deterministic coverage statements from the three evidence files and template."""
from __future__ import annotations

import argparse
from pathlib import Path

from kyvvu_integration_tests.catalogue import load_catalogue, read_yaml, template_path

START = "<!-- BEGIN GENERATED COVERAGE -->"
END = "<!-- END GENERATED COVERAGE -->"


def render_coverage(package: Path) -> str:
    catalogue = load_catalogue(package, captures=False)
    rules = {rule["id"]: rule for rule in read_yaml(template_path(package))["rules"]}
    lines = [START, "", "| Event | AAG mapping or reason ignored | Capture |", "| --- | --- | --- |"]
    for event in catalogue.events:
        mappings = []
        for rule_id in event.get("rules", []):
            behavior = rules[rule_id]["behavior"]
            # Dynamic values remain visible: a derived context field is not a guarantee of every verb.
            mapping = behavior["kind"] + " " + behavior.get("verb", "")
            mappings.append(f"`{rule_id}` → {mapping.strip()}")
        meaning = "; ".join(mappings) or "Ignored: " + catalogue.ignored[event["name"]]
        capture = event.get("not_capturable", "Captured")
        lines.append(f"| {event['name']} | {meaning.replace('|', '&#124;')} | {capture} |")
    lines += ["", "Catalogue sources:"]
    lines.extend(f"- [{source['version']}]({source['url']})" for source in catalogue.sources)
    lines += ["", END]
    return "\n".join(lines)


def update_page(package: Path, *, check: bool = False) -> bool:
    page = package / "docs/index.md"
    text = page.read_text()
    if text.count(START) != 1 or text.count(END) != 1:
        raise ValueError(f"{page}: requires exactly one coverage marker pair")
    before, remainder = text.split(START)
    _, after = remainder.split(END)
    generated = before + render_coverage(package) + after
    if check:
        return generated == text
    page.write_text(generated)
    return True


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("packages", nargs="+", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if not all(update_page(package, check=args.check) for package in args.packages):
        parser.exit(1, "coverage statement is stale; regenerate it\n")
