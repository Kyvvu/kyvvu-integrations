"""decorator integration action batches conform to the pinned Agent Action Grammar contract."""

from __future__ import annotations

from kyvvu_integration_tests.engine_source import engine_source

import hashlib
import json
import re
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
import yaml
from kyvvu_engine import KyvvuSettings
from pydantic import ValidationError

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu.schemas import ActionKind, Behavior, Verb

AAG = engine_source(Path(__file__).resolve().parents[3]) / "conformance/aag"
SCHEMA = AAG / "action.schema.json"
VOCABULARY = AAG / "vocabulary.yaml"
OTLP_MAPPING = AAG / "otlp-mapping.md"
PIN = AAG / "pin.json"
ALLOWED = AAG / "allowed_differences.yaml"

# These Git blob IDs were checked against the AAG repository at each commit.
# Updating the pin requires reviewing the new commit's blobs here as well, so
# changing both a vendored file and its pin.json hash cannot mask source drift.
SOURCE_BLOBS_BY_COMMIT = {
    "f61a77ef9f75a085e3f8af156e8b42500cc06cc0": {
        "action.schema.json": "de9d8d40d69d52ce1ec5febd3a187e4b7b2eba4a",
        "vocabulary.yaml": "b25e44ae2b6536876cca67d2a96568bd5fa9d62b",
    },
    "e2f8d09ff6aa56edac81971ef64cf080a1ef85cb": {
        "action.schema.json": "de9d8d40d69d52ce1ec5febd3a187e4b7b2eba4a",
        "vocabulary.yaml": "b25e44ae2b6536876cca67d2a96568bd5fa9d62b",
    },
    "2ad78d8cffbd885ff43054b8e45d547fc1e5494c": {
        "action.schema.json": "7e405a33682a13d364a2009c6582db14fb7119fa",
        "vocabulary.yaml": "5e5a1e2ea35c4a8b4e6381f8db18f0c97c278d78",
    },
    "0cb797dd68b7b88a7c42471b2120986b819c9bac": {
        "action.schema.json": "1e81f9a16f8309a77d263aaa6996009c37e355e7",
        "vocabulary.yaml": "c7d3505c2bca27753c60b4a5ab4a700cb70cb7f7",
        "otlp-mapping.md": "6059e1ce9ce753771a2286645460da9e7ba49b06",
    },
    # The upstream AAG changes merged: the same three files, unchanged from its head above.
    "be0d286405f58d4d3972801ec0a4047fa3ae643c": {
        "action.schema.json": "1e81f9a16f8309a77d263aaa6996009c37e355e7",
        "vocabulary.yaml": "c7d3505c2bca27753c60b4a5ab4a700cb70cb7f7",
        "otlp-mapping.md": "6059e1ce9ce753771a2286645460da9e7ba49b06",
    },
}
DIFFERENCE_FIELDS = {
    "missing_action_id": "action_id",
    "credential_verb_set": "step.credential + verb",
    "property_key_conventions": "properties.model",
}


def _git_blob_id(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


@dataclass
class Batch:
    agent_id: str
    task_id: str
    steps: list[dict[str, Any]]
    source_steps: list[Behavior] = field(default_factory=list)


@dataclass
class BatchSink:
    """Collect the exact payload the decorator integration would hand to a trace exporter."""

    runs_inline: bool = True
    batches: list[Batch] = field(default_factory=list)
    recorded_by_task: dict[str, list[Behavior]] = field(default_factory=dict)

    def export_task(self, agent_id: str, task_id: str, steps: list[dict[str, Any]]) -> bool:
        source_steps = self.recorded_by_task.pop(task_id, [])
        assert len(source_steps) == len(steps), "Every exported step needs its recorded source"
        assert [source.kind.value for source in source_steps] == [step["kind"] for step in steps]
        assert [source.action_id for source in source_steps] == [step.get("action_id") for step in steps]
        self.batches.append(Batch(agent_id, task_id, deepcopy(steps), source_steps))
        return True


def _wire_kind(step: dict[str, Any]) -> Any:
    return step["kind"]


def _client(log_payloads: str = "full") -> tuple[Kyvvu, BatchSink]:
    kv = Kyvvu(
        agent_id="aag-test-agent",
        settings=KyvvuSettings(
            policies=[], log_location="none", sweep_enabled=False, log_payloads=log_payloads,
        ),
    )
    sink = BatchSink()
    runner = kv.runner
    runner._exporters.append(sink)
    original_record = runner.record

    def capture_record(step: Behavior, context: Any = None) -> Behavior:
        recorded = original_record(step, context)
        sink.recorded_by_task.setdefault(recorded.task_id, []).append(recorded)
        return recorded

    runner.record = capture_record
    return kv, sink


def _decorator_batches(log_payloads: str = "full") -> list[Batch]:
    kv, sink = _client(log_payloads)

    @kv.step(ActionKind.task_start)
    def start() -> None:
        pass

    @kv.step(ActionKind.task_idle)
    def idle() -> None:
        pass

    @kv.step(ActionKind.task_end)
    def end() -> None:
        pass

    @kv.step(ActionKind.task_error)
    def error() -> None:
        pass

    start()
    steps = (
        (ActionKind.step_resource, Verb.GET),
        (ActionKind.step_message, Verb.POST),
        (ActionKind.step_self, Verb.GET),
        (ActionKind.step_model, None),
        (ActionKind.step_credential, Verb.GET),
        (ActionKind.step_credential, Verb.POST),
        (ActionKind.step_credential, Verb.PATCH),
        (ActionKind.step_credential, Verb.DELETE),
        (ActionKind.step_exec, None),
        (ActionKind.step_gate, None),
        (ActionKind.step_unknown, None),
    )
    for action_kind, verb in steps:
        @kv.step(action_kind, verb, step_name=action_kind.value)
        def perform(value: str) -> str:
            return value

        perform("sample")
    idle()
    end()

    # task.error closes its task, so exercise it in its own complete batch.
    start()
    error()

    emitted_kinds = {_wire_kind(step) for batch in sink.batches for step in batch.steps}
    assert emitted_kinds == {action_kind.value for action_kind in ActionKind}
    credential_verbs = {
        step["verb"] for batch in sink.batches for step in batch.steps
        if _wire_kind(step) == ActionKind.step_credential.value
    }
    assert credential_verbs == {verb.value for verb in Verb}
    outputs = [
        step["output"] for batch in sink.batches for step in batch.steps
        if step["kind"].startswith("step.")
    ]
    if log_payloads == "metadata_only":
        assert all(output["redacted"] is True and output["keys"] for output in outputs)
    else:
        assert all(output["result"] == "sample" for output in outputs)
    return sink.batches


def _manual_batches(log_payloads: str = "full") -> list[Batch]:
    kv, sink = _client(log_payloads)
    kv.start_task("manual-task", meta={"parent_task_id": "parent-task"})
    kv.add_step(
        ActionKind.step_resource,
        "read_record",
        verb=Verb.GET,
        input={"record_id": "r-1"},
        output={"record_id": "r-1"},
    )
    kv.end_task()
    assert [_wire_kind(step) for step in sink.batches[0].steps] == [
        "task.start", "step.resource", "task.end",
    ]
    return sink.batches


def _load_contract() -> tuple[dict[str, Any], dict[str, Any], set[str]]:
    assert SCHEMA.is_file(), f"Vendored AAG schema missing: {SCHEMA}"
    assert VOCABULARY.is_file(), f"Vendored AAG vocabulary missing: {VOCABULARY}"
    assert OTLP_MAPPING.is_file(), f"Vendored AAG OTLP mapping missing: {OTLP_MAPPING}"
    assert ALLOWED.is_file(), f"Reviewed AAG differences missing: {ALLOWED}"
    schema = json.loads(SCHEMA.read_text())
    vocabulary = yaml.safe_load(VOCABULARY.read_text())
    entries = yaml.safe_load(ALLOWED.read_text())
    assert isinstance(entries, list), "Allowed differences must be a list"
    allowed: set[str] = set()
    for entry in entries:
        assert isinstance(entry, dict)
        assert isinstance(entry.get("id"), str) and entry["id"]
        assert entry["id"] in DIFFERENCE_FIELDS, f"Unknown allowed difference: {entry['id']}"
        assert entry.get("field") == DIFFERENCE_FIELDS[entry["id"]], (
            f"{entry['id']} must document field {DIFFERENCE_FIELDS[entry['id']]!r}"
        )
        assert re.fullmatch(r"#\d+", str(entry.get("issue", ""))), entry
        assert entry["id"] not in allowed, f"Duplicate allowed difference: {entry['id']}"
        allowed.add(entry["id"])
    return schema, vocabulary, allowed


def _translate_step(batch: Batch, wire: dict[str, Any]) -> tuple[dict[str, Any], set[str]]:
    """Apply only named, countable exceptions to one emitted wire step."""
    action = dict(wire)
    differences: set[str] = set()

    assert "type" not in action, "AAG action field 'type' was renamed to 'kind'"
    assert all(value is not None for value in action.values()), "Absent wire fields must be omitted"

    if action.get("kind") == "task.start" and "aag_version" not in action:
        differences.add("missing_aag_version")

    action["agent_id"] = batch.agent_id
    action["task_id"] = batch.task_id
    return action, differences


def _other_observed_differences(batches: list[Batch], vocabulary: dict[str, Any]) -> set[str]:
    """Track accepted limits that the structural schema alone cannot detect."""
    observed: set[str] = set()
    aag_credential_verbs = set(vocabulary["action_kinds"]["step.credential"]["verbs"])
    sdk_credential_verbs: set[str] = set()
    for verb in aag_credential_verbs:
        try:
            Behavior(
                agent_id="aag-test-agent", task_id="probe", step_name="credential",
                kind=ActionKind.step_credential, verb=Verb(verb),
            )
        except ValidationError:
            continue
        sdk_credential_verbs.add(verb)
    if sdk_credential_verbs != aag_credential_verbs:
        observed.add("credential_verb_set")

    suggested_paths = {leaf["path"] for leaf in vocabulary["properties"]["suggested_leaves"]}
    if "model" in suggested_paths and any(
        step.get("kind") == "step.model"
        and isinstance(step.get("properties", {}).get("model"), dict)
        for batch in batches for step in batch.steps
    ):
        observed.add("property_key_conventions")
    return observed


def _validate_batches(
    batches: list[Batch], schema: dict[str, Any], vocabulary: dict[str, Any], allowed: set[str],
) -> None:
    from jsonschema import Draft202012Validator, FormatChecker

    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    observed = _other_observed_differences(batches, vocabulary)
    unlisted = observed - allowed
    assert not unlisted, f"Unlisted AAG differences: {sorted(unlisted)}"
    expected_version = vocabulary["version"] + ("-partial" if allowed else "")
    start_version_presence: list[bool] = []
    assert batches and all(batch.steps for batch in batches)
    for batch in batches:
        for wire in batch.steps:
            action, differences = _translate_step(batch, wire)
            observed.update(differences)
            unlisted = differences - allowed
            assert not unlisted, f"Unlisted AAG differences: {sorted(unlisted)} in {wire!r}"
            if action["kind"] == "task.start":
                has_version = "aag_version" in action
                start_version_presence.append(has_version)
                if has_version:
                    assert action["aag_version"] == expected_version
            validator.validate(action)
    assert start_version_presence and len(set(start_version_presence)) == 1, (
        "Every task.start must agree on whether it declares aag_version"
    )
    stale = allowed - observed
    assert not stale, f"Allowed AAG differences no longer needed: {sorted(stale)}"


def test_vendored_aag_schema_and_vocabulary_match_the_recorded_pin() -> None:
    assert PIN.is_file(), f"AAG source pin missing: {PIN}"
    pin = json.loads(PIN.read_text())
    assert pin["repo"] == "https://github.com/Kyvvu/AAG"
    assert re.fullmatch(r"[0-9a-f]{40}", pin["commit"])
    source_blobs = SOURCE_BLOBS_BY_COMMIT.get(pin["commit"])
    assert source_blobs is not None, "Review the AAG source blobs when updating the pin"
    assert isinstance(pin.get("refresh_command"), str) and pin["refresh_command"]
    assert pin["refresh_command"] == (
        "python3 scripts/update-aag-fixtures.py --source ../AAG --commit " + pin["commit"]
    )
    assert pin["version"] == yaml.safe_load(VOCABULARY.read_text())["version"]
    assert f"AAG {pin['version']}" in json.loads(SCHEMA.read_text())["description"]
    for name in ("action.schema.json", "vocabulary.yaml", "otlp-mapping.md"):
        data = (AAG / name).read_bytes()
        assert _git_blob_id(data) == source_blobs[name], f"Vendored {name} differs from the pinned AAG commit"
        digest = hashlib.sha256(data).hexdigest()
        assert pin["sha256"][name] == digest, f"Vendored {name} differs from its pin"


@pytest.mark.parametrize("mismatched_file", ["action.schema.json", "vocabulary.yaml", "otlp-mapping.md"])
def test_pin_rejects_mismatched_source_blob(
    monkeypatch: pytest.MonkeyPatch, mismatched_file: str,
) -> None:
    """Each vendored file must match its independently reviewed source blob."""
    pin = json.loads(PIN.read_text())
    source_blobs = dict(SOURCE_BLOBS_BY_COMMIT[pin["commit"]])
    source_blobs[mismatched_file] = "0" * 40
    monkeypatch.setitem(SOURCE_BLOBS_BY_COMMIT, pin["commit"], source_blobs)
    expected_error = f"Vendored {re.escape(mismatched_file)} differs from the pinned AAG commit"
    with pytest.raises(AssertionError, match=expected_error):
        test_vendored_aag_schema_and_vocabulary_match_the_recorded_pin()


@pytest.mark.parametrize("log_payloads", ["full", "metadata_only"])
def test_decorator_and_manual_steps_validate_against_aag(log_payloads: str) -> None:
    batches = (
        _decorator_batches(log_payloads)
        + _manual_batches(log_payloads)
    )
    markers = [wire for batch in batches for wire in batch.steps if wire["kind"].startswith("task.")]
    assert markers
    assert all("input" not in wire and "output" not in wire for wire in markers)
    if log_payloads == "metadata_only":
        gate = next(wire for batch in batches for wire in batch.steps if wire["kind"] == "step.gate")
        assert gate["output"]["decision"] == "pass"
        assert gate["output"]["redacted"] is True
        assert "result" not in gate["output"]
    from conformance.aag import check_batches

    check_batches(batches)


def test_completed_gates_validate_with_a_decision_and_no_gate_exception() -> None:
    batches = _decorator_batches() + _manual_batches()
    schema, vocabulary, allowed = _load_contract()
    assert "gate_output_decision" not in allowed
    gates = [
        step for batch in batches for step in batch.steps
        if step["kind"] == "step.gate"
    ]
    assert gates
    for gate in gates:
        assert gate["properties"]["kind"] in {"human", "guardrail"}
        assert "guard" not in gate["properties"]
        assert gate["output"]["decision"] in {"pass", "deny"}
    _validate_batches(batches, schema, vocabulary, allowed)


def test_pinned_aag_gate_contract_requires_completed_decisions() -> None:
    from jsonschema import Draft202012Validator, FormatChecker

    pin = json.loads(PIN.read_text(encoding="utf-8"))
    source_blobs = SOURCE_BLOBS_BY_COMMIT[pin["commit"]]
    for name in ("action.schema.json", "vocabulary.yaml", "otlp-mapping.md"):
        data = (AAG / name).read_bytes()
        assert _git_blob_id(data) == source_blobs[name]
        assert hashlib.sha256(data).hexdigest() == pin["sha256"][name]

    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))
    vocabulary = yaml.safe_load(VOCABULARY.read_text(encoding="utf-8"))
    assert pin["version"] == vocabulary["version"]
    gate_kind = next(
        leaf for leaf in vocabulary["properties"]["suggested_leaves"]
        if leaf["path"] == "kind" and leaf.get("scoped_to") == "step.gate"
    )
    assert set(gate_kind["values"]) == {"human", "guardrail"}
    assert "guard" not in vocabulary["properties"]["groups"]

    gate = {
        "agent_id": "agent", "task_id": "task", "timestamp": "2026-10-13T00:00:00Z",
        "step_name": "review", "kind": "step.gate", "properties": {"kind": "human"},
    }
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    assert validator.is_valid(gate)  # An intended gate has no decision yet.
    for decision in ("pass", "deny"):
        assert validator.is_valid({**gate, "output": {"decision": decision}})
    assert not validator.is_valid({**gate, "output": {}})
    assert not validator.is_valid({**gate, "output": {"decision": "fail"}})


def test_sdk_steps_emit_aag_kind_without_a_translation() -> None:
    batches = _decorator_batches() + _manual_batches()
    schema, vocabulary, allowed = _load_contract()

    assert "kind_field" not in allowed
    for batch in batches:
        for wire in batch.steps:
            assert "kind" in wire
            assert "type" not in wire
            action, differences = _translate_step(batch, wire)
            assert action["kind"] == wire["kind"]
    _validate_batches(batches, schema, vocabulary, allowed)


def test_emitted_sequences_reach_aag_without_translation() -> None:
    from jsonschema import Draft202012Validator
    from jsonschema import ValidationError as JsonSchemaValidationError

    batches = _decorator_batches() + _manual_batches()
    schema, vocabulary, allowed = _load_contract()
    assert "step_sequence_field" not in allowed

    for batch in batches:
        for wire in batch.steps:
            assert isinstance(wire.get("seq"), int)
            assert "step" not in wire
            action, differences = _translate_step(batch, wire)
            assert action["seq"] == wire["seq"]
            assert "step_sequence_field" not in differences
    _validate_batches(batches, schema, vocabulary, allowed)

    legacy = Batch("agent", "task", [])
    for old_ordinal in (1, None):
        old_wire = {
            "kind": "step.model",
            "step_name": "generate",
            "timestamp": "2026-10-13T00:00:00Z",
            "step": old_ordinal,
        }
        translated = {**old_wire, "agent_id": legacy.agent_id, "task_id": legacy.task_id}
        with pytest.raises(JsonSchemaValidationError, match="Additional properties"):
            Draft202012Validator(schema).validate(translated)


@pytest.mark.parametrize(
    "batches", [_decorator_batches, _manual_batches],
    ids=["decorator", "manual"],
)
def test_sdk_export_omits_marker_action_ids_and_keeps_behavioral_action_ids(
    batches: Any,
) -> None:
    exported = [wire for batch in batches() for wire in batch.steps]
    markers = [
        wire for wire in exported
        if str(_wire_kind(wire)).startswith("task.")
    ]
    behaviors = [
        wire for wire in exported
        if str(_wire_kind(wire)).startswith("step.")
    ]
    assert markers
    assert behaviors
    assert all(isinstance(wire.get("action_id"), str) and wire["action_id"] for wire in behaviors)
    assert all("action_id" not in wire for wire in markers)


def test_action_id_is_not_an_allowed_aag_difference() -> None:
    _, _, allowed = _load_contract()
    assert "missing_action_id" not in allowed


def test_every_sdk_task_start_declares_the_pinned_aag_version() -> None:
    batches = _decorator_batches() + _manual_batches()
    _, vocabulary, allowed = _load_contract()
    expected = vocabulary["version"] + ("-partial" if allowed else "")
    starts = [
        (source, wire)
        for batch in batches for source, wire in zip(batch.source_steps, batch.steps)
        if source.kind == ActionKind.task_start
    ]
    assert starts
    for source, wire in starts:
        assert source.model_dump(mode="json")["aag_version"] == expected
        assert wire["aag_version"] == expected
    assert all(
        "aag_version" not in wire
        for batch in batches for wire in batch.steps
        if _wire_kind(wire) != ActionKind.task_start.value
    )


def test_missing_task_start_version_is_not_an_allowed_difference() -> None:
    _, _, allowed = _load_contract()
    assert "missing_aag_version" not in allowed


def test_defaulted_emission_time_uses_the_full_aag_version() -> None:
    schema, vocabulary, _ = _load_contract()
    source = Behavior(
        agent_id="agent", task_id="task", kind=ActionKind.task_start,
        step_name="start", timestamp="2026-10-09T00:00:00Z",
    )
    start = Batch("agent", "task", [{
        "agent_id": "agent", "task_id": "task", "kind": "task.start",
        "step_name": "start", "timestamp": "2026-10-09T00:00:00Z",
        "aag_version": vocabulary["version"],
    }], [source])
    assert "defaulted_timestamp" not in _other_observed_differences([start], vocabulary)

    # A fully conformant start uses the unsuffixed version.
    _validate_batches([start], schema, vocabulary, set())
    start.steps[0]["aag_version"] += "-partial"
    with pytest.raises(AssertionError):
        _validate_batches([start], schema, vocabulary, set())

    start.source_steps = [Behavior(
        agent_id="agent", task_id="task", kind=ActionKind.task_start,
        step_name="start",
    )]
    start.steps[0]["timestamp"] = start.source_steps[0].timestamp.isoformat()
    assert "defaulted_timestamp" not in _other_observed_differences([start], vocabulary)
    # The engine's default is an emission time and needs no AAG allowance.
    start.steps[0]["aag_version"] = vocabulary["version"]
    _validate_batches([start], schema, vocabulary, set())
    start.steps[0]["aag_version"] += "-partial"
    with pytest.raises(AssertionError):
        _validate_batches([start], schema, vocabulary, set())


def test_allowed_differences_identify_the_fields_they_exempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _load_contract()
    invalid = tmp_path / "allowed_differences.yaml"
    invalid.write_text(yaml.safe_dump([
        {"id": "credential_verb_set", "field": "unrelated.field", "issue": "credential verb validation"},
    ]))
    monkeypatch.setitem(_load_contract.__globals__, "ALLOWED", invalid)
    with pytest.raises(AssertionError, match="must document field"):
        _load_contract()


def test_unlisted_wire_fields_and_unneeded_exceptions_fail_conformance() -> None:
    batches = _decorator_batches() + _manual_batches()
    schema, vocabulary, allowed = _load_contract()
    _validate_batches(batches, schema, vocabulary, allowed)

    from jsonschema import ValidationError as JsonSchemaValidationError

    # A null value is never translated into a valid AAG action.
    with pytest.raises(AssertionError, match="Absent wire fields must be omitted"):
        _translate_step(batches[0], {"kind": "task.end", "meta": None})

    extra_field = deepcopy(batches)
    extra_field[0].steps[0]["unexpected_field"] = "must be rejected"
    with pytest.raises(JsonSchemaValidationError, match="Additional properties"):
        _validate_batches(extra_field, schema, vocabulary, allowed)

    old_field = deepcopy(batches)
    old_field[0].steps[0]["type"] = old_field[0].steps[0].pop("kind")
    with pytest.raises(AssertionError, match="'type' was renamed to 'kind'"):
        _validate_batches(old_field, schema, vocabulary, allowed)

    duplicate_field = deepcopy(batches)
    duplicate_field[0].steps[0]["type"] = duplicate_field[0].steps[0]["kind"]
    with pytest.raises(AssertionError, match="'type' was renamed to 'kind'"):
        _validate_batches(duplicate_field, schema, vocabulary, allowed)

    unexpected_model_verb = deepcopy(batches)
    model_step = next(
        step for batch in unexpected_model_verb for step in batch.steps
        if step["kind"] == "step.model"
    )
    model_step["verb"] = "DELETE"
    with pytest.raises(JsonSchemaValidationError):
        _validate_batches(unexpected_model_verb, schema, vocabulary, allowed)

    invalid_gate_decision = deepcopy(batches)
    gate = next(
        step for batch in invalid_gate_decision for step in batch.steps
        if step["kind"] == "step.gate" and step.get("output") is not None
    )
    gate["output"]["decision"] = "maybe"
    with pytest.raises(JsonSchemaValidationError):
        _validate_batches(invalid_gate_decision, schema, vocabulary, allowed)

    stale_batches = deepcopy(batches)
    for batch in stale_batches:
        for wire in batch.steps:
            if wire["kind"] == "task.start":
                wire["aag_version"] = vocabulary["version"] + "-partial"
    with pytest.raises(AssertionError, match="no longer needed"):
        _validate_batches(stale_batches, schema, vocabulary, allowed | {"obsolete_exception"})


def test_unlisted_observed_property_difference_fails_conformance() -> None:
    batches = _decorator_batches() + _manual_batches()
    schema, vocabulary, allowed = _load_contract()
    assert "property_key_conventions" not in allowed
    assert "property_key_conventions" not in _other_observed_differences(batches, vocabulary)
    _validate_batches(batches, schema, vocabulary, allowed)

    invalid = deepcopy(batches)
    model_step = next(
        step for batch in invalid for step in batch.steps
        if step.get("kind") == "step.model"
    )
    model_step.setdefault("properties", {})["model"] = {"name": "legacy-shape"}
    assert "property_key_conventions" in _other_observed_differences(invalid, vocabulary)
    with pytest.raises(AssertionError, match="Unlisted AAG differences.*property_key_conventions"):
        _validate_batches(invalid, schema, vocabulary, allowed)


def test_parent_task_id_is_canonical_and_non_object_meta_is_rejected() -> None:
    from jsonschema import Draft202012Validator
    from jsonschema import ValidationError as JsonSchemaValidationError

    schema, _, _ = _load_contract()
    batches = _manual_batches()
    start = batches[0].steps[0]
    translated, differences = _translate_step(batches[0], start)
    assert start["parent_task_id"] == "parent-task"
    assert "meta" not in start
    assert translated["parent_task_id"] == start["parent_task_id"]
    assert not differences
    Draft202012Validator(schema).validate(translated)

    translated["meta"] = "invalid"
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(translated)


@pytest.mark.parametrize("field_name", ["input", "output"])
def test_pinned_schema_rejects_scalar_payloads(field_name: str) -> None:
    from jsonschema import Draft202012Validator
    from jsonschema import ValidationError as JsonSchemaValidationError

    schema, _, _ = _load_contract()
    action = {
        "agent_id": "agent", "task_id": "task", "timestamp": "2026-10-13T00:00:00Z",
        "step_name": "execute", "kind": "step.exec", field_name: "scalar",
    }
    with pytest.raises(JsonSchemaValidationError):
        Draft202012Validator(schema).validate(action)


def test_exported_task_boundaries_carry_agent_context_without_redundant_task_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The exported AAG stream retains context and uses kind for lifecycle state."""
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    batches = _decorator_batches() + _manual_batches()
    markers = [
        step for batch in batches for step in batch.steps
        if step["kind"].startswith("task.")
    ]
    assert markers
    for marker in markers:
        assert not {"status", "name", "description"} & marker["properties"].get("task", {}).keys()
        if marker["kind"] == "task.start":
            assert marker["properties"]["agent"] == {
                "risk_classification": "minimal",
                "environment": "production",
            }


@pytest.mark.parametrize('mode', ['full', 'metadata_only'])
def test_oversized_payload_and_provenance_obey_export_privacy(mode):
    kv, sink = _client(mode)
    value = 'private-payload-' * 100_000

    @kv.step(kind='step.exec')
    def execute(value):
        return len(value)

    try:
        kv.start_task(task_id='oversize-privacy')
        with pytest.raises(KyvvuBlockedError):
            execute(value)
        with pytest.raises(KyvvuBlockedError):
            kv.end_task()
        assert kv.runner.flush()
        steps = [step for batch in sink.batches for step in batch.steps]
        step = next(s for s in steps if s['kind'] == 'step.exec')
        if mode == 'full':
            assert len(step['input']['value']) < 65_536
            assert step['input']['value'].startswith('private-payload-')
            assert step['properties']['template_truncation']
        else:
            assert 'private-payload-' not in str(step)
            assert 'template_truncation' not in step.get('properties', {})
    finally:
        kv.runner.stop()
