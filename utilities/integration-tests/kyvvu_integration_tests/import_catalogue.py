"""Convert a manually reviewed list of documented events to a draft catalogue."""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml

from kyvvu_integration_tests.catalogue import read_yaml
from kyvvu_integration_tests.factory_io import text, unique_events, write_new


def build_catalogue(document: dict[str, Any]) -> dict[str, Any]:
    sources: list[dict[str, str]] = []
    events = []
    for entry in unique_events(document.get("events")):
        url = text(entry.get("url"), "documentation URL")
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.netloc:
            raise ValueError("documentation URL must be HTTPS with a host")
        source = {"url": url, "version": text(entry.get("version"), "documentation version or snapshot date")}
        fields = entry.get("payload_fields")
        if not isinstance(fields, list):
            raise ValueError("payload_fields must be a list of field paths")
        fields = [text(field, "payload field") for field in fields]
        if source not in sources:
            sources.append(source)
        event = {"name": entry["name"], "rules": [], "source": source, "payload_fields": fields}
        if "description" in entry:
            event["description"] = text(entry["description"], "description")
        events.append(event)
    if not events:
        raise ValueError("documented events must not be empty")
    return {"version": 1, "sources": sources, "events": events}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("documented_events", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New catalogue file; refuses to overwrite")
    args = parser.parse_args()
    try:
        write_new(args.output, build_catalogue(read_yaml(args.documented_events)))
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
