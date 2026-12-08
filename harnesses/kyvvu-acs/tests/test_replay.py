# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Replay dedup and timestamp skew."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from kyvvu_acs.acs.envelope import AcsErrorCode
from kyvvu_acs.acs.envelope import AcsError
from kyvvu_acs.acs.replay import ReplayGuard

from tests.conftest import now_iso


def test_duplicate_request_id_rejected() -> None:
    """A repeated request_id in the same session is a replay."""
    guard = ReplayGuard()
    guard.check_and_record("s1", "r1", None, now_iso())
    with pytest.raises(AcsError) as exc:
        guard.check_and_record("s1", "r1", None, now_iso())
    assert exc.value.code == AcsErrorCode.REPLAY_DETECTED


def test_duplicate_nonce_rejected() -> None:
    """A repeated nonce in the same session is a replay."""
    guard = ReplayGuard()
    guard.check_and_record("s1", "r1", "nonce-abc", now_iso())
    with pytest.raises(AcsError) as exc:
        guard.check_and_record("s1", "r2", "nonce-abc", now_iso())
    assert exc.value.code == AcsErrorCode.REPLAY_DETECTED


def test_same_request_id_different_session_ok() -> None:
    """Dedup is per-session: the same request_id in another session is fine."""
    guard = ReplayGuard()
    guard.check_and_record("s1", "r1", None, now_iso())
    guard.check_and_record("s2", "r1", None, now_iso())  # no raise


def test_stale_timestamp_rejected() -> None:
    """A timestamp older than the skew window is rejected."""
    guard = ReplayGuard(skew_window_ms=1000)
    stale = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
    with pytest.raises(AcsError) as exc:
        guard.check_and_record("s1", "r1", None, stale)
    assert exc.value.code == AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW


def test_future_timestamp_rejected() -> None:
    """A timestamp too far in the future is rejected too (either direction)."""
    guard = ReplayGuard(skew_window_ms=1000)
    future = (datetime.now(timezone.utc) + timedelta(seconds=10)).isoformat()
    with pytest.raises(AcsError) as exc:
        guard.check_and_record("s1", "r1", None, future)
    assert exc.value.code == AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW


def test_unparseable_timestamp_rejected() -> None:
    """A missing/garbage timestamp is out of window."""
    guard = ReplayGuard()
    with pytest.raises(AcsError) as exc:
        guard.check_and_record("s1", "r1", None, "not-a-time")
    assert exc.value.code == AcsErrorCode.TIMESTAMP_OUT_OF_WINDOW
