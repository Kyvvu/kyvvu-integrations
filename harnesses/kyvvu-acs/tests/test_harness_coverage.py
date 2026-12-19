# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The mock harness's ``full`` scenario covers every method, as it claims.

The harness docstring and the docs page say the ``full`` scenario drives every
method once. This test holds that to the source of truth: every ``steps/*``
method in ``acs/hooks.py`` — plus ``system/ping`` — must appear in the methods
the harness posts for ``full``. It reads the list the harness exposes
(:func:`mock_harness.scenario_methods`) rather than re-deriving it, so adding a
hook to ``HOOK_TABLE`` and forgetting the harness fails here.
"""

from __future__ import annotations

import sys
from pathlib import Path

from kyvvu_acs.acs.hooks import STEP_METHODS

_HARNESS_DIR = Path(__file__).resolve().parents[1] / "harness"
sys.path.insert(0, str(_HARNESS_DIR))
import mock_harness  # noqa: E402


def test_full_scenario_covers_every_method() -> None:
    """Every steps/* hook and system/ping appears in the full scenario."""
    required = set(STEP_METHODS) | {"system/ping"}
    posted = mock_harness.scenario_methods("full")
    missing = required - posted
    assert not missing, f"the full scenario is missing: {sorted(missing)}"


def test_skill_unload_precedes_session_end() -> None:
    """skillUnload must come before sessionEnd — a skill cannot leave after the task ends."""
    events = mock_harness.session_events("full", "s", "a")
    methods = [e.method for e in events]
    assert "steps/skillUnload" in methods and "steps/sessionEnd" in methods
    assert methods.index("steps/skillUnload") < methods.index("steps/sessionEnd")
