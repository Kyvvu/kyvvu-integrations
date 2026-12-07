"""Exercise the factory tools as an integration author would invoke them."""
from pathlib import Path
import subprocess
import sys

import pytest
import yaml
from kyvvu_templates import BehaviorTemplate

FIXTURE = Path(__file__).parent / "fixtures/proposer"


def run_tool(module: str, *args: object) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 - fixed Python module commands with local test fixtures
        [sys.executable, "-m", f"kyvvu_integration_tests.{module}", *map(str, args)],
        capture_output=True, text=True, check=False,
    )


def test_propose_unaccounted_events_without_changing_integration(tmp_path: Path) -> None:
    before = {path: path.read_bytes() for path in FIXTURE.rglob("*") if path.is_file()}
    output = tmp_path / "review.yaml"
    result = run_tool("propose", FIXTURE, "--output", output)
    assert result.returncode == 0, result.stderr
    assert "on_file_write" in result.stdout and "on_heartbeat" not in result.stdout
    data = yaml.safe_load(output.read_text())
    assert data["format_version"] == 2
    assert [item["event"] for item in data["review"]] == [
        "on_file_write", "on_command_start", "on_custom_signal",
    ]
    assert data["review"][0]["cases"] == ["write"]
    assert data["review"][0]["closest_rules"][0]["id"] == "existing_read"
    assert data["review"][2]["warnings"]
    template = BehaviorTemplate.from_path(output)
    write = template.match({"event": "on_file_write", "path": "/local", "content": "new"})
    assert write == {"kind": "step.resource", "verb": "POST", "step_name": "on_file_write",
                     "input": {"event": "on_file_write", "path": "/local", "content": "new"}}
    assert template.match({"event": "on_command_start"})["kind"] == "step.exec"
    assert template.match({"event": "on_custom_signal"})["kind"] == "step.unknown"
    assert {path: path.read_bytes() for path in before} == before
    assert run_tool("propose", FIXTURE, "--output", output).returncode != 0


def test_proposer_refuses_output_inside_integration() -> None:
    result = run_tool("propose", FIXTURE, "--output", FIXTURE / "new.template.yaml")
    assert result.returncode != 0
    assert "outside the integration" in result.stderr


def test_import_documented_events(tmp_path: Path) -> None:
    source = tmp_path / "documented.yaml"
    source.write_text(yaml.safe_dump({"events": [
        {"url": "https://example.com/events", "version": "2.0", "name": name,
         "payload_fields": ["path", "options.mode"], "description": "Before reading."}
        for name in ["on_file_read", "on_file_write"]
    ]}))
    output = tmp_path / "catalogue.yaml"
    result = run_tool("import_catalogue", source, "--output", output)
    assert result.returncode == 0, result.stderr
    data = yaml.safe_load(output.read_text())
    assert data["version"] == 1
    assert data["sources"] == [{"url": "https://example.com/events", "version": "2.0"}]
    assert [event["name"] for event in data["events"]] == ["on_file_read", "on_file_write"]
    assert all(event["rules"] == [] for event in data["events"])
    assert data["events"][0]["payload_fields"] == ["path", "options.mode"]
    assert data["events"][0]["source"] == data["sources"][0]
    assert data["events"][0]["description"] == "Before reading."
    assert run_tool("import_catalogue", source, "--output", output).returncode != 0


@pytest.mark.parametrize("change", [
    {"url": "http://example.com/events"}, {"version": ""}, {"name": ""},
    {"payload_fields": "path"}, {"payload_fields": [1]},
])
def test_import_rejects_bad_documentation_input(tmp_path: Path, change: dict[str, object]) -> None:
    event = {"url": "https://example.com/events", "version": "2", "name": "read", "payload_fields": []}
    event.update(change)
    source = tmp_path / "input.yaml"
    source.write_text(yaml.safe_dump({"events": [event]}))
    output = tmp_path / "catalogue.yaml"
    assert run_tool("import_catalogue", source, "--output", output).returncode != 0
    assert not output.exists()


def test_import_rejects_duplicate_names(tmp_path: Path) -> None:
    event = {"url": "https://example.com/events", "version": "2", "name": "read", "payload_fields": []}
    source = tmp_path / "input.yaml"
    source.write_text(yaml.safe_dump({"events": [event, event]}))
    result = run_tool("import_catalogue", source, "--output", tmp_path / "catalogue.yaml")
    assert result.returncode != 0
    assert "unique" in result.stderr


@pytest.mark.parametrize(("name", "context", "kind", "verb"), [
    ("on_model_call", {}, "step.model", None),
    ("LLMStart", {}, "step.model", None),
    ("on_chat_model_start", {}, "step.model", None),
    ("on_file_update", {"path": "/local"}, "step.resource", "PATCH"),
    ("BeforeMessage", {}, "step.message", None),
    ("on_file_delete", {"path": "/local"}, "step.resource", "DELETE"),
    ("on_dispatch", {"arguments": {"command": "echo example"}}, "step.exec", None),
])
def test_proposer_infers_from_name_and_nested_payload(
    tmp_path: Path, name: str, context: dict[str, object], kind: str, verb: str | None,
) -> None:
    import shutil

    package = tmp_path / "integration"
    shutil.copytree(FIXTURE, package)
    (package / "events/catalogue.yaml").write_text(yaml.safe_dump({
        "version": 1, "sources": [{"url": "https://example.com/events", "version": "2"}],
        "events": [{"name": name, "rules": []}],
    }))
    (package / "events/captured.yaml").write_text(yaml.safe_dump({"cases": [
        {"id": "capture", "event": name, "context": {"hook_event_name": name, **context}},
    ]}))
    output = tmp_path / "review.yaml"
    result = run_tool("propose", package, "--output", output)
    assert result.returncode == 0, result.stderr
    behavior = BehaviorTemplate.from_path(output).match({"hook_event_name": name, **context})
    assert behavior["kind"] == kind
    assert behavior.get("verb") == verb
    assert BehaviorTemplate.from_path(output).match({"hook_event_name": "other"}) is None
    second = tmp_path / "second.yaml"
    assert run_tool("propose", package, "--output", second).returncode == 0
    assert output.read_bytes() == second.read_bytes()


def test_proposer_handles_colliding_rule_ids_and_no_pending_events(tmp_path: Path) -> None:
    import shutil

    package = tmp_path / "integration"
    shutil.copytree(FIXTURE, package)
    path = package / "demo/templates/demo.template.yaml"
    path.write_text(path.read_text().replace("existing_read", "proposed_on_file_write"))
    output = tmp_path / "review.yaml"
    assert run_tool("propose", package, "--output", output).returncode == 0
    data = yaml.safe_load(output.read_text())
    assert data["rules"][0]["id"] == "proposed_on_file_write_new"
    catalogue_path = package / "events/catalogue.yaml"
    catalogue = yaml.safe_load(catalogue_path.read_text())
    for event in catalogue["events"]:
        event["rules"] = ["proposed_on_file_write"]
    catalogue_path.write_text(yaml.safe_dump(catalogue))
    empty = tmp_path / "empty.yaml"
    assert run_tool("propose", package, "--output", empty).returncode == 0
    assert yaml.safe_load(empty.read_text())["rules"] == []


@pytest.mark.parametrize(("name", "kind", "warning"), [
    ("wrap_run", "step.unknown", "review: lifecycle"),
    ("run", "step.unknown", "review: lifecycle"),
    ("tool_approval", "step.gate", "approval"),
    ("approval_required", "step.gate", "approval"),
    ("on_interrupt", "step.unknown", "review: lifecycle"),
    ("on_gate", "step.gate", "approval"),
])
@pytest.mark.parametrize("payload", [{"messages": []}, {"command": "local"}])
def test_proposer_reviews_lifecycle_and_approval_before_payload(
    name: str, kind: str, warning: str, payload: dict[str, object],
) -> None:
    from kyvvu_integration_tests.propose import propose_event

    rule, review = propose_event(
        {"name": name, "rules": []},
        [{"id": "capture", "event": name,
          "context": {"event": name, **payload}}],
        [], set(),
    )
    template = BehaviorTemplate({"name": "review", "format_version": 2, "rules": [rule]})
    assert template.match({"event": name})["kind"] == kind
    assert any(warning in item for item in review["warnings"])
