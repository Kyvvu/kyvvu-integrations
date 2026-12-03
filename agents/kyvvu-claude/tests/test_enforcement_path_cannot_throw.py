# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Audit/telemetry on the enforcement path must never be able to raise.

``handle_hook`` converts ANY exception into ``{}`` — an allow verdict. So any
code reachable from ``handle_pre_tool_use`` that can raise is a potential
fail-open, and code whose *purpose* is to report non-enforcement is the worst
place for that: reporting the problem would cause the problem. Worse still for
the code that *decides* on non-enforcement: an exception there converts
a deliberate deny into a permit, which is a straight inversion.

This class of defect has appeared four times in this area (a validator raising
on a whole policy batch, an audit write raising on a full disk, and an
unguarded ``print`` that turned a block into an allow under a
``BrokenPipeError`` — exactly what a hook subprocess sees when its parent goes
away), so it gets a permanent test rather than a comment.
"""
from __future__ import annotations

from unittest.mock import patch

import pytest
from kyvvu_engine.schemas import PolicyLoadState, PolicyStatus

from kyvvu_claude import session_handlers as hooks, policy_state, session_log
from kyvvu_claude.policy_state import LoadOutcome


def _unavailable() -> LoadOutcome:
    """An outcome in which nothing is enforced and something is broken."""
    return LoadOutcome(
        status=PolicyStatus(load_state=PolicyLoadState.unavailable),
        cause=policy_state.UnavailableCause.no_usable_cache,
    )


def _empty_source() -> LoadOutcome:
    """An outcome in which the source answered, and its answer was "none"."""
    return LoadOutcome(status=PolicyStatus(load_state=PolicyLoadState.none_configured))


class TestReportPolicyStateSurvivesABrokenStderr:
    """A hook subprocess whose parent has gone away must not turn a report into a raise."""

    def test_a_broken_stderr_is_swallowed(self):
        class Sink:
            def write(self, _text):
                raise BrokenPipeError("parent is gone")

            def flush(self):
                pass

        with patch("sys.stderr", Sink()):
            hooks._report_policy_state(_unavailable(), None)


class TestReportPolicyStateNeverRaises:
    """The durable half of the non-enforcement notice."""

    def test_log_write_failure_is_swallowed(self):
        with patch.object(
            session_log, "log_session_event",
            side_effect=OSError(28, "No space left on device"),
        ):
            hooks._report_policy_state(_unavailable(), None)

    def test_a_broken_formatter_is_swallowed(self):
        with patch.object(
            policy_state, "enforcement_warning", side_effect=RuntimeError("boom")
        ):
            hooks._report_policy_state(_unavailable(), None)

    def test_silent_when_the_session_is_governed(self):
        calls = []
        with patch.object(session_log, "log_session_event", lambda *a, **k: calls.append(a)):
            hooks._report_policy_state(
                LoadOutcome(
                    status=PolicyStatus(
                        load_state=PolicyLoadState.enforcing, policy_count=3
                    )
                ),
                None,
            )
            hooks._report_policy_state(_empty_source(), None)
        assert calls == []


class TestTheUnenforcedVerdictCannotBeInverted:
    """A deny that cannot be *explained* must still be a deny.

    This is the new inversion risk non-enforcement reporting introduces: before it, this branch
    always returned ``{}``, so an exception in it changed nothing. Now it can
    return a deny, and ``handle_hook``'s catch-all would silently convert that
    into the allow the deny exists to prevent.
    """

    def test_a_broken_log_write_still_denies(self, tmp_path):
        with patch.object(
            session_log, "log_blocked", side_effect=OSError(28, "No space left")
        ):
            result = hooks._unenforced_verdict(
                _unavailable(),
                enforce=True,
                tool_name="Bash",
                summary="rm -rf /",
                log_file=tmp_path / "session.log",
            )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a_broken_message_formatter_still_denies(self, tmp_path):
        with patch.object(policy_state, "deny_reason", side_effect=RuntimeError("boom")):
            result = hooks._unenforced_verdict(
                _unavailable(),
                enforce=True,
                tool_name="Bash",
                summary="rm -rf /",
                log_file=tmp_path / "session.log",
            )

        out = result["hookSpecificOutput"]
        assert out["permissionDecision"] == "deny"
        assert out["permissionDecisionReason"]

    def test_an_unrecognisable_state_denies_under_enforce(self, tmp_path):
        """An unclassified state is not evidence of enforcement."""
        with patch.object(policy_state, "is_unavailable", side_effect=KeyError("?")):
            result = hooks._unenforced_verdict(
                _unavailable(),
                enforce=True,
                tool_name="Bash",
                summary="rm -rf /",
                log_file=tmp_path / "session.log",
            )

        assert result["hookSpecificOutput"]["permissionDecision"] == "deny"

    def test_a_broken_log_write_still_allows_in_monitor_mode(self, tmp_path):
        with patch.object(
            session_log, "log_unchecked", side_effect=OSError(28, "No space left")
        ):
            result = hooks._unenforced_verdict(
                _unavailable(),
                enforce=False,
                tool_name="Bash",
                summary="ls",
                log_file=tmp_path / "session.log",
            )

        assert result == {}

    @pytest.mark.parametrize("enforce", [True, False])
    def test_an_empty_source_is_never_denied(self, enforce, tmp_path):
        """``no_policies_configured`` stays an allow in BOTH modes."""
        result = hooks._unenforced_verdict(
            _empty_source(),
            enforce=enforce,
            tool_name="Read",
            summary="/tmp/x",  # noqa: S108 - literal path is test input, not a temporary file created here
            log_file=tmp_path / "session.log",
        )

        assert result == {}
