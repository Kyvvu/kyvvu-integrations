# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The captured event fixtures validate, and cover every method in the hook table.

``tests/events/`` holds one schema-valid envelope per method. This validates
every file against the vendored ACS schemas and fails when a method in
``acs/hooks.py`` has no fixture — so adding a hook without a fixture is caught.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from kyvvu_acs.acs import schemas
from kyvvu_acs.acs.hooks import STEP_METHODS

_EVENTS = Path(__file__).resolve().parent / "events"
_FILES = sorted(_EVENTS.glob("*.json"))


@pytest.mark.parametrize("path", _FILES, ids=lambda p: p.name)
def test_event_fixture_is_schema_valid(path: Path) -> None:
    """Every captured envelope validates against the ACS schemas."""
    envelope = json.loads(path.read_text(encoding="utf-8"))
    method = envelope["method"]
    if method in schemas.supported_methods():
        assert schemas.validate(method, envelope) is None, f"{path.name} is schema-invalid"


def test_every_step_method_has_a_fixture() -> None:
    """Each of the 19 steps/* methods has at least one captured envelope."""
    methods_seen = set()
    for path in _FILES:
        envelope = json.loads(path.read_text(encoding="utf-8"))
        methods_seen.add(envelope["method"])
    missing = {m for m in STEP_METHODS if m not in methods_seen}
    assert not missing, f"no event fixture for: {sorted(missing)}"


def test_special_case_fixtures_present() -> None:
    """The two special cases the ACS mapping contract names: a command with no raw_command, and a
    user_message agentTrigger."""
    names = {p.name for p in _FILES}
    assert "toolCallRequest_command_no_raw.json" in names
    trigger = json.loads((_EVENTS / "agentTrigger.json").read_text(encoding="utf-8"))
    assert trigger["params"]["payload"]["trigger_type"] == "user_message"
    no_raw = json.loads((_EVENTS / "toolCallRequest_command_no_raw.json").read_text(encoding="utf-8"))
    assert "raw_command" not in no_raw["params"]["payload"]
    assert no_raw["params"]["payload"]["arguments"]["command"]["value"]
