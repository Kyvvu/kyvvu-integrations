# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS template's match keys are known context keys, so loading it is quiet.

``kyvvu_templates`` logs a warning for a match key outside ``KNOWN_MATCH_KEYS``
so a typo is visible. Every key the ACS context builder sets is a real context
key, so the shipped template must load without one, and a key added to the
builder later must be added to ``KNOWN_MATCH_KEYS`` too.
"""

from __future__ import annotations

import logging

import pytest
from kyvvu_templates.schema import KNOWN_MATCH_KEYS

from kyvvu_acs.acs.decider import Hook
from kyvvu_acs.mapping import build_context, load_acs_template


def test_loading_the_shipped_acs_template_logs_no_unknown_key_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.WARNING, logger="kyvvu.templates"):
        load_acs_template()
    assert [r.getMessage() for r in caplog.records if r.name == "kyvvu.templates"] == []


def test_every_tool_call_request_context_key_is_a_known_match_key() -> None:
    hook = Hook(
        method="steps/toolCallRequest", session_id="s", agent_id="a", request_id="r1",
        timestamp="2026-01-01T00:00:00Z",
        payload={"tool": {"name": "Bash"}, "arguments": {"command": {"value": "ls"}}},
    )
    unknown = sorted(set(build_context(hook)) - KNOWN_MATCH_KEYS)
    assert unknown == []
