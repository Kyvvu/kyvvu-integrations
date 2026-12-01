"""Read and validate the event evidence at the package boundary."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any
import tomllib

import yaml


def read_yaml(path: Path) -> dict[str, Any]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"{path}: expected a YAML mapping")
    return value


def module_path(package: Path) -> Path:
    project = tomllib.loads((package / "pyproject.toml").read_text())
    return package / str(project["tool"]["setuptools"]["packages"]["find"]["include"][0])


def template_path(package: Path) -> Path:
    paths = list((module_path(package) / "templates").glob("*.template.yaml"))
    if len(paths) != 1:
        raise ValueError(f"{package}: expected one template")
    return paths[0]


@dataclass(frozen=True)
class Catalogue:
    events: list[dict[str, Any]]
    ignored: dict[str, str]
    cases: list[dict[str, Any]]
    sources: list[dict[str, str]]

    @classmethod
    def load(cls, directory: Path, rules: list[dict[str, Any]], *, captures: bool = True) -> Catalogue:
        data = read_yaml(directory / "catalogue.yaml")
        if data.get("version") != 1 or not data.get("sources"):
            raise ValueError("catalogue requires version: 1 and source URLs/versions")
        for source in data["sources"]:
            if not source.get("url", "").startswith("https://") or not source.get("version"):
                raise ValueError("each source requires an HTTPS URL and version")
        events = data["events"]
        names = [event["name"] for event in events]
        if not names or len(set(names)) != len(names):
            raise ValueError("event names must be nonempty and unique")
        ignored = read_yaml(directory / "ignored.yaml")["ignored"]
        if set(ignored) - set(names) or any(not str(reason).strip() for reason in ignored.values()):
            raise ValueError("ignored events must be catalogued and have reasons")
        rule_ids = {rule["id"] for rule in rules}
        for event in events:
            name = event["name"]
            if bool(event.get("rules")) == (name in ignored):
                raise ValueError(f"{name}: must be mapped or ignored, exclusively")
            if set(event.get("rules", [])) - rule_ids:
                raise ValueError(f"{name}: names an unknown template rule")
            if event.get("not_capturable") is not None and not event["not_capturable"].strip():
                raise ValueError(f"{name}: not_capturable requires a reason")
        if not captures:
            return cls(events, ignored, [], data["sources"])
        cases = read_yaml(directory / "captured.yaml")["cases"]
        case_ids = [case["id"] for case in cases]
        if len(set(case_ids)) != len(case_ids):
            raise ValueError("capture IDs must be unique")
        if any(case["event"] not in names for case in cases):
            raise ValueError("capture names an uncatalogued event")
        if {case["rule"] for case in cases if case.get("rule")} != rule_ids:
            raise ValueError("every template rule requires a captured case; no stale rule cases")
        for case in cases:
            event = next(event for event in events if event["name"] == case["event"])
            if case.get("rule") and case["rule"] not in event.get("rules", []):
                raise ValueError(f"{case['event']}: fixture rule disagrees with catalogue")
        return cls(events, ignored, cases, data["sources"])


def load_catalogue(package: Path, *, captures: bool = True) -> Catalogue:
    return Catalogue.load(package / "events", read_yaml(template_path(package))["rules"], captures=captures)
