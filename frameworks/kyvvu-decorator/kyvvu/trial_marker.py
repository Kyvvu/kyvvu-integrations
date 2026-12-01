# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The opt-in local trial marker written by ``kyvvu try`` (#426, for #445).

#445 needs to know that someone tried the engine offline before they signed
up, so the try → signup edge of the funnel can be measured without a network
call anywhere in the free path. This module is that record: a small JSON file
under ``~/.kyvvu/``, written **only** when the user asks for it, read by
whatever later stage wants it, and sent nowhere by anything here.

Three properties, each load-bearing:

**Opt-in, with no default-on variant.** ``kyvvu try`` writes nothing unless
``--record-trial`` is passed. Telemetry a user cannot decline is a dark
pattern, and it is a particularly bad one in a governance product: a tool whose
pitch is "you decide what your agent may do" cannot help itself to a record the
user did not agree to. There is deliberately no environment variable that flips
the default the other way — an opt-in that an installer can pre-enable is not
opt-in.

**Declining costs nothing.** Every command works identically with no marker.
Nothing reads this file to decide what to enforce, what to print, or whether to
run. :func:`read_marker` returning ``None`` is the normal case.

**Local only.** Writing the file is the whole feature. Nothing in this module
opens a socket, and nothing may be added here that does. A later stage that
wants to *use* the marker — #445's signup attribution — has to ask the user
again at that point, because consent to record locally is not consent to
transmit.

What is recorded is deliberately thin: an opaque random id, when the first and
last run happened, when the first run that actually *blocked* happened, how
many runs there were, the installed version, which *kind* of policy source was
used, and the counts of allow / warn / block. No
file paths (not even the manifest's), no step names, no agent content, no
hostname, no username, no environment variables. The id is random per marker
and is not derived from anything about the machine, so it identifies the
marker, not the person.

Google Python Style Guide: https://google.github.io/styleguide/pyguide.html
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any, Dict, Optional

from kyvvu.__version__ import __version__

# Same directory as the CLI's config.toml, and for the same reason: one place a
# user can inspect or delete. Module-level so tests can redirect it, matching
# ``kyvvu_cli.config``.
_MARKER_DIR = Path.home() / ".kyvvu"
_MARKER_FILE = _MARKER_DIR / "try-marker.json"

# Bumped only if the shape changes incompatibly. A reader that does not
# recognise the version must treat the marker as absent rather than guess.
MARKER_SCHEMA_VERSION = 1

# The one-line invitation printed when a run was *not* recorded. Stated as a
# constant so the CLI and its tests cannot drift on the wording of the only
# place the user is asked.
OPT_IN_HINT = (
    "No trial record was written. Pass --record-trial to keep a local note "
    "of this run (opt-in, stays on this machine, sent nowhere); "
    "--forget-trial deletes it."
)


def marker_path() -> Path:
    """Return the marker's path. Indirection so tests can redirect it."""
    return _MARKER_FILE


def read_marker() -> Optional[Dict[str, Any]]:
    """Return the recorded marker, or ``None`` when there is nothing to read.

    Never raises. A missing file, an unreadable one, malformed JSON, a
    non-object payload and an unrecognised schema version all read as "no
    marker": this is an optional breadcrumb, and no caller should have to
    guard a read of it.

    Returns:
        The marker dict, or ``None``.
    """
    try:
        raw = _MARKER_FILE.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict):
        return None
    if data.get("schema") != MARKER_SCHEMA_VERSION:
        return None
    return data


def record_run(
    *,
    policy_source: str,
    decisions: Dict[str, int],
    blocked: bool,
) -> Optional[Path]:
    """Record one ``kyvvu try`` run, creating or updating the marker.

    Called only when the user has opted in. Repeated runs update the same
    marker: ``run_count`` increments, ``last_run_at`` and the outcome counts
    are replaced with this run's, and ``trial_id`` / ``first_run_at`` are
    preserved so the record describes one trial rather than the latest run of
    it.

    Args:
        policy_source: Which *kind* of source enforced the run — ``"example"``
            or ``"manifest"``. Never a path.
        decisions: Count of ``allow`` / ``warn`` / ``block`` verdicts.
        blocked: Whether the run reached a visible block, which is the funnel
            event #445 actually cares about. The first run for which this is
            true also sets ``first_block_at``, which is never overwritten
            afterwards.

    Returns:
        The path written, or ``None`` when it could not be written.

    Never raises. It runs *after* the report the user asked for has already
    succeeded, so a read-only ``$HOME`` or a read-only rootfs must not turn a
    working demo into a traceback and a non-zero exit. An optional breadcrumb
    that can fail the command it decorates is worse than no breadcrumb, and
    the sibling readers (:func:`read_marker`, :func:`forget_marker`) are
    already unraisable for the same reason.
    """
    existing = read_marker() or {}
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    marker: Dict[str, Any] = {
        "schema": MARKER_SCHEMA_VERSION,
        "trial_id": str(existing.get("trial_id") or uuid.uuid4()),
        "first_run_at": str(existing.get("first_run_at") or now),
        "last_run_at": now,
        "run_count": int(existing.get("run_count") or 0) + 1,
        "kyvvu_version": __version__,
        "policy_source": policy_source,
        "decisions": {key: int(decisions.get(key, 0)) for key in ("allow", "warn", "block")},
        "blocked": bool(blocked),
    }
    # The first run that reached a block, preserved across later runs. #445's
    # headline number is "time from `pip install` to first observed block", and
    # `first_run_at` alone cannot give it: a marker with run_count=4 and
    # blocked=True says only that the *latest* run blocked. Recorded as an
    # addition rather than a schema bump because every reader already tolerates
    # a key it does not know, and an absent key is exactly the honest answer for
    # a marker written before this existed.
    first_block_at = existing.get("first_block_at")
    if blocked and not first_block_at:
        first_block_at = now
    if first_block_at:
        marker["first_block_at"] = str(first_block_at)
    try:
        _MARKER_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
        _MARKER_FILE.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8")
        os.chmod(_MARKER_FILE, 0o600)
    except OSError:
        return None
    return _MARKER_FILE


class ForgetResult(str, Enum):
    """What :func:`forget_marker` actually managed to do.

    A boolean could not tell "there was nothing there" from "it is still
    there" — and for a privacy affordance, telling someone their data is gone
    while it remains is the worst available outcome. Three states, because
    there are three.

    Values
    ------
    deleted:
        The marker existed and is gone.
    absent:
        There was no marker to delete.
    failed:
        A marker is there and could not be removed. The caller must say so and
        exit non-zero.
    """

    deleted = "deleted"
    absent = "absent"
    failed = "failed"


def forget_marker() -> ForgetResult:
    """Delete the marker.

    Never raises.

    Returns:
        Which :class:`ForgetResult` happened.
    """
    try:
        _MARKER_FILE.unlink()
    except FileNotFoundError:
        return ForgetResult.absent
    except OSError:
        return ForgetResult.failed
    return ForgetResult.deleted


__all__ = [
    "MARKER_SCHEMA_VERSION",
    "OPT_IN_HINT",
    "ForgetResult",
    "forget_marker",
    "marker_path",
    "read_marker",
    "record_run",
]
