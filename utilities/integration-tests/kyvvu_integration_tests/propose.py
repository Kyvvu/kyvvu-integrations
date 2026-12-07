"""Propose format-2 rules for unaccounted catalogue events in a separate review file."""
from __future__ import annotations

import argparse
from pathlib import Path
import re
from typing import Any

import yaml
from kyvvu_templates import BehaviorTemplate

from kyvvu_integration_tests.catalogue import read_yaml, template_path
from kyvvu_integration_tests.factory_io import records, unique_events, write_new


# These are suggestions, never classifications performed by an integration mapper.
INFERENCES = (
    ({"command", "shell", "exec", "execute", "bash"}, "step.exec", None),
    ({"update", "patch", "edit"}, "step.resource", "PATCH"),
    ({"write", "create", "save", "insert", "content"}, "step.resource", "POST"),
    ({"delete", "remove", "unlink"}, "step.resource", "DELETE"),
    ({"read", "get", "fetch", "retrieve", "retriever", "search", "path", "url"}, "step.resource", "GET"),
    ({"llm", "model", "completion", "reason", "think"}, "step.model", None),
    ({"message", "chat", "prompt", "messages"}, "step.message", None),
    ({"tool", "function"}, "step.exec", None),
)


def tokens(value: str) -> set[str]:
    separated = re.sub(r"([A-Z]+)([A-Z][a-z])", r"\1_\2", value)
    separated = re.sub(r"([a-z])([A-Z])", r"\1_\2", separated)
    return set(re.findall(r"[a-z]+", separated.lower())) - {"on", "before", "after", "start", "end"}


def field_paths(value: dict[str, Any], prefix: str = "") -> set[str]:
    paths = set()
    for key, child in value.items():
        path = prefix + str(key)
        paths.add(path)
        if isinstance(child, dict):
            paths.update(field_paths(child, path + "."))
    return paths


def infer(name: str, fields: set[str]) -> tuple[dict[str, Any], str]:
    named = tokens(name)
    if named & {"approval", "approve", "gate"}:
        return {"kind": "step.gate"}, "review: approval candidate; verify the native answer is bound to its call."
    if named & {"run", "lifecycle", "interrupt", "interrupted", "resume", "session", "task"}:
        return {"kind": "step.unknown"}, (
            "review: lifecycle; verify task boundaries or settlement before proposing a step."
        )
    # Prefer the named operation to incidental payload fields such as a file path.
    for evidence, label in ((named, "event name"), (tokens(" ".join(sorted(fields))), "payload fields")):
        for hints, kind, verb in INFERENCES:
            overlap = evidence & hints
            if overlap:
                behavior: dict[str, Any] = {"kind": kind}
                if verb:
                    behavior["verb"] = verb
                return behavior, f"{label}: {', '.join(sorted(overlap))}"
    return {"kind": "step.unknown"}, "No recognised name or payload hints; review the action kind."


def closest_rules(
    name: str, fields: set[str], rules: list[dict[str, Any]], cases: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    target = tokens(name) | fields
    ranked = []
    for rule in rules:
        evidence = tokens(rule["id"]) | tokens(str(rule.get("match", {}).get("event", "")))
        for case in cases:
            if case.get("rule") == rule["id"]:
                evidence |= tokens(case["event"]) | field_paths(case.get("context", {}))
        score = len(target & evidence) / len(target | evidence) if target | evidence else 0.0
        if score:
            ranked.append({"id": rule["id"], "score": round(score, 3), "behavior": rule["behavior"]})
    return sorted(ranked, key=lambda item: (-item["score"], item["id"]))[:3]


def propose_event(
    event: dict[str, Any], cases: list[dict[str, Any]], rules: list[dict[str, Any]],
    used_ids: set[str],
) -> tuple[dict[str, Any], dict[str, Any]]:
    name = event["name"]
    captures = [case for case in cases if case["event"] == name]
    fields = set(event.get("payload_fields", []))
    for case in captures:
        fields.update(field_paths(case["context"]))
    behavior, reason = infer(name, fields)
    behavior.update({"step_name": name, "input": {"$expr": "raw"}})
    warnings = ["Review kind, verb, properties and enforcement timing before accepting."]
    if not captures:
        warnings.append("No captured case; selector assumes context.event. Capture and verify before use.")
    if event.get("not_capturable"):
        warnings.append("Not independently capturable: " + event["not_capturable"])
    if behavior["kind"] == "step.unknown" or reason.startswith("review:"):
        warnings.append(reason)
    # Only use a discriminator actually observed in every captured context.
    selectors = [key for key, value in (captures[0]["context"] if captures else {}).items()
                 if value == name and all(case["context"].get(key) == name for case in captures)]
    selector = "event" if "event" in selectors or not selectors else sorted(selectors)[0]
    if captures and not selectors:
        warnings.append("No stable event discriminator in captures; review context.event selector.")
    rule_id = "proposed_" + (re.sub(r"[^a-zA-Z0-9_]+", "_", name).strip("_") or "event")
    while rule_id in used_ids:
        rule_id += "_new"
    used_ids.add(rule_id)
    rule = {"id": rule_id, "description": event.get("description", name),
            "match": {selector: name}, "behavior": behavior}
    review = {"event": name, "rule": rule_id, "catalogue_entry": event,
              "cases": [case["id"] for case in captures], "inference": reason,
              "closest_rules": closest_rules(name, fields, rules, cases), "warnings": warnings}
    return rule, review


def propose(package: Path) -> dict[str, Any]:
    # Deliberately allow pending events: the finished-catalogue validator rejects them.
    catalogue = read_yaml(package / "events/catalogue.yaml")
    events = unique_events(catalogue.get("events"))
    ignored = read_yaml(package / "events/ignored.yaml").get("ignored")
    if not isinstance(ignored, dict):
        raise ValueError("ignored must be a mapping")
    cases = records(read_yaml(package / "events/captured.yaml").get("cases"), "cases")
    template = read_yaml(template_path(package))
    BehaviorTemplate(template)  # Reject invalid neighbours before suggesting anything.
    rules = template.get("rules", [])
    used_ids = {rule["id"] for rule in rules}
    proposals, review = [], []
    for event in events:
        if event.get("rules") or event["name"] in ignored:
            continue
        rule, notes = propose_event(event, cases, rules, used_ids)
        proposals.append(rule)
        review.append(notes)
    result = {"name": "review-proposals", "format_version": 2, "rules": proposals, "review": review}
    BehaviorTemplate(result)
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--output", type=Path, required=True, help="New review file outside the integration")
    args = parser.parse_args()
    try:
        if args.output.resolve().is_relative_to(args.package.resolve()):
            raise ValueError("review output must be outside the integration")
        data = propose(args.package)
        write_new(args.output, data)
    except (OSError, ValueError, yaml.YAMLError) as exc:
        parser.exit(1, f"{exc}\n")
    for item in data["review"]:
        print(f"{item['event']}: {item['rule']}")
    print(f"{len(data['rules'])} proposals written to {args.output}; human review required")


if __name__ == "__main__":
    main()
