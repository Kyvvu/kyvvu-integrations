"""Session state owned by the Claude event endpoint inside kyvvu-serve.

Task identity, transcript cursors, spawn links, delivered verdicts and native
approval attempts survive a sidecar restart in private session files. The
stateless console hooks never load or mutate this state. Engine history and
trace export remain the resident runner's responsibility.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, fields
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kyvvu_claude.config import CONFIG_DIR
from kyvvu_claude.secure_storage import secure_dir, secure_open, secure_write

SESSIONS_DIR = CONFIG_DIR / "sessions"
_SESSION_ID_PATTERN = re.compile(r"[A-Za-z0-9_-]{1,128}")
#: In-flight PreToolUse verdicts a session keeps for redelivery.
_VERDICTS_LIMIT = 64


def valid_session_id(session_id: object) -> bool:
    """Whether an untrusted hook id is a single, bounded filename component."""
    return isinstance(session_id, str) and _SESSION_ID_PATTERN.fullmatch(session_id) is not None


def _now_iso() -> str:
    """Return current UTC time in ISO 8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass
class SessionState:
    """In-memory representation of a session state file.

    Identity and correlation only. The session's steps are the engine's
    history, kept by the session's ``kyvvu-serve``; a state file written by
    a version that journaled them loads with the shadow keys (``history``,
    ``pending_export`` and friends) ignored, and persisting drops them.

    Attributes:
        session_id: Claude Code session identifier.
        task_id: Kyvvu task identifier (UUID4).
        started_at: ISO 8601 timestamp of session creation.
        created_at_ns: Creation instant in wall-clock nanoseconds, for
            ordering a task against a replacement created moments later. See
            the field comment for why this is not a monotonic clock.
        last_activity_at: ISO 8601 timestamp of last hook invocation.
        policy_cache_untrusted: ``True`` once this session has established
            that the on-disk policy cache may be obsolete, so later hook
            processes stop treating it as the source's current answer.
        transcript_cursors: Per-``transcript_path`` read cursors. A single
            Claude Code session can produce *multiple* transcript files: the
            main session transcript plus one separate file per sub-agent
            (``…/{sessionId}/subagents/agent-{agentId}.jsonl``). Each path
            advances independently, so the cursor must be keyed by path —
            applying a single shared offset across files silently skips or
            double-counts ``step.model`` records (issue #237).
    """

    session_id: str
    task_id: str
    started_at: str = field(default_factory=_now_iso)
    # Creation instant with enough resolution to order two states that a
    # human-readable timestamp would call simultaneous. `started_at` has
    # second granularity, which is not enough to tell a task from the
    # replacement that succeeded it milliseconds later -- and telling those
    # apart is exactly what stops a slow SessionEnd from claiming a task it
    # never saw. Absent from pre-existing session files, which `from_dict`
    # leaves at 0 so they always read as older than anything asking.
    #
    # Wall clock, deliberately, despite this being an ordering value.
    # CLOCK_MONOTONIC counts from boot and this number is written to a file
    # that outlives one: the stale sweep keeps sessions for 24h, so a state
    # created late in one boot would read as newer than a SessionEnd running
    # early in the next, become permanently unclaimable, and be swept away
    # unflushed. A backward clock step during a /clear can defeat the guard,
    # which is only ever a return to the pre-guard behaviour.
    created_at_ns: int = field(default_factory=time.time_ns)
    last_activity_at: str = field(default_factory=_now_iso)
    # The count of steps this session recorded, kept only as a rotation
    # marker: an unexpected SessionStart (``/clear`` whose SessionEnd never
    # arrived) tells a task that already took steps from one that has not.
    # The steps themselves are the serve's; nothing else may read this as a
    # history length.
    step_counter: int = 0
    transcript_cursors: dict[str, int] = field(default_factory=dict)
    # Sub-agent partial-order stamping (issue #237). ``subagent_links`` maps a
    # sub-agent correlation tag -> the parent ``Agent``/``Task`` step that
    # spawned it (the parent->child back-reference). ``pending_spawn_steps`` is
    # a FIFO of spawn steps observed via ``SubagentStart`` that have not yet
    # been claimed by a child tag. ``pending_spawn_by_tag`` allows an exact
    # agent_id match when the lifecycle hook provides one.
    subagent_links: dict[str, int] = field(default_factory=dict)
    pending_spawn_steps: list[int] = field(default_factory=list)
    pending_spawn_by_tag: dict[str, int] = field(default_factory=dict)
    last_spawn_step: int | None = None
    # Set when SessionStart discovered that the policy cache may not describe
    # reality -- most importantly when it could not WRITE the outcome of a
    # failed fetch to it. A cache-only PreToolUse process cannot find that out
    # for itself: it would read the last successful envelope, and if that
    # envelope said "the source has no policies" it would allow everything
    # under enforce, on the strength of a file we already knew was obsolete.
    # Carried here rather than in the cache file for the obvious reason -- the
    # case worth carrying is the one where the cache file is unwritable (#414).
    policy_cache_untrusted: bool = False
    # The verdict each in-flight PreToolUse got, keyed by its ``tool_use_id``.
    # Claude Code can deliver one PreToolUse twice; the serve takes an
    # ``action_id`` once, so the redelivery is answered from here rather than
    # re-evaluated. Settled by the call's PostToolUse; bounded, oldest first,
    # for a call that never completes (a deny has no PostToolUse).
    verdicts: dict[str, dict[str, Any]] = field(default_factory=dict)
    approval_project: str = ""
    approval_settings: dict[str, list[int]] = field(default_factory=dict)
    approval_prompt_safe: bool = False
    pending_gates: dict[str, dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SessionState:
        """Build a ``SessionState`` from a persisted dict, tolerating drift.

        Ignores unknown keys (forward compatibility) and migrates the legacy
        single-int ``transcript_lines_read`` cursor from older session files
        into the per-path ``transcript_cursors`` map (issue #237). The legacy
        value, if present, is parked under the ``"__legacy__"`` key so it is
        never silently dropped; the first hook call with a real
        ``transcript_path`` re-keys it appropriately.

        Args:
            raw: The decoded JSON dict from a session state file.

        Returns:
            A populated ``SessionState``.
        """
        known = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in raw.items() if k in known}
        # A session file written before this field existed is, by definition,
        # older than any live caller -- 0 makes it claimable rather than
        # accidentally unclaimable.
        if not isinstance(kwargs.get("created_at_ns"), int):
            kwargs["created_at_ns"] = 0

        cursors = kwargs.get("transcript_cursors")
        if not isinstance(cursors, dict):
            cursors = {}
        # Migrate legacy single-int cursor from pre-#237 session files.
        legacy = raw.get("transcript_lines_read")
        if isinstance(legacy, int) and "__legacy__" not in cursors:
            cursors["__legacy__"] = legacy
        kwargs["transcript_cursors"] = cursors
        if not isinstance(kwargs.get("verdicts"), dict):
            kwargs["verdicts"] = {}

        return cls(**kwargs)

    def note_verdict(self, tool_use_id: str, verdict: dict[str, Any]) -> None:
        """Remember the verdict *tool_use_id* got, for a redelivered PreToolUse."""
        self.verdicts.pop(tool_use_id, None)
        while len(self.verdicts) >= _VERDICTS_LIMIT:
            self.verdicts.pop(next(iter(self.verdicts)))
        self.verdicts[tool_use_id] = verdict

    def record_step(
        self,
        step: dict[str, Any],
        history_limit: int | None = None,
        **_: Any,
    ) -> None:
        """Advance the session's step counter; the step itself is not kept.

        The engine in the session's ``kyvvu-serve`` owns the history, so
        recording on the hook side is only the count: the rotation logic
        reads it to tell a task that already took steps from one that has
        not. Every argument stays so a caller written against the journaled
        version keeps working -- the step, its cap, and the positional cap
        the old journal passed -- and all are ignored.

        Args:
            step: The recorded step (ignored; retained for call-site
                compatibility).
            history_limit: The old journal cap (ignored).
        """
        self.step_counter += 1

    def cursor_for(self, transcript_path: str) -> int:
        """Return the read cursor for *transcript_path* (0 if unseen).

        On first lookup of an unseen path, inherits a pending legacy cursor
        (from a migrated pre-#237 session file) so resumed sessions don't
        re-replay the whole main transcript. The legacy value is consumed once.

        Args:
            transcript_path: The transcript file path from the hook event.

        Returns:
            Number of lines already processed for this path.
        """
        if transcript_path in self.transcript_cursors:
            return self.transcript_cursors[transcript_path]
        legacy = self.transcript_cursors.pop("__legacy__", None)
        if legacy is not None:
            self.transcript_cursors[transcript_path] = legacy
            return legacy
        return 0

    def set_cursor(self, transcript_path: str, lines_read: int) -> None:
        """Record the read cursor for *transcript_path*.

        Args:
            transcript_path: The transcript file path from the hook event.
            lines_read: New total number of lines processed for this path.
        """
        self.transcript_cursors[transcript_path] = lines_read

    def note_spawn(self, spawn_step: int, tag: str = "") -> None:
        """Record a sub-agent spawn (a ``SubagentStart``) awaiting a child tag.

        ``SubagentStart`` carries the agent's id/type but not the parent
        ``Agent``/``Task`` step number directly. Queue the most-recent parent
        spawn step, retaining the id for a child transcript tag match when
        available (issues #237 and #421).

        Args:
            spawn_step: The step number of the parent ``Agent``/``Task`` call
                that initiated this sub-agent.
            tag: The lifecycle hook's agent id, when available.
        """
        self.pending_spawn_steps.append(spawn_step)
        if tag:
            self.pending_spawn_by_tag[tag] = spawn_step

    def link_spawn(self, tag: str) -> int | None:
        """Resolve (and cache) the spawn step for sub-agent *tag*.

        On first sight of *tag*, claims its matching lifecycle spawn when
        available, otherwise the oldest pending spawn step (FIFO), and
        remembers the mapping; subsequent calls return the cached value. Falls
        back to ``last_spawn_step`` when no ``SubagentStart`` was observed (e.g.
        the lifecycle hooks are not installed) so a back-reference is still
        recorded when a parent ``Agent``/``Task`` step exists.

        When the lifecycle id does not match the transcript tag, FIFO assignment
        remains best-effort under concurrent fan-out (issue #421).

        Args:
            tag: The sub-agent correlation tag.

        Returns:
            The linked parent spawn step, or ``None`` when no spawn is known.
        """
        if tag in self.subagent_links:
            return self.subagent_links[tag]
        if tag in self.pending_spawn_by_tag:
            spawn = self.pending_spawn_by_tag.pop(tag)
            self.pending_spawn_steps.remove(spawn)
        elif self.pending_spawn_steps:
            spawn = self.pending_spawn_steps.pop(0)
            for pending_tag, pending_step in self.pending_spawn_by_tag.items():
                if pending_step == spawn:
                    del self.pending_spawn_by_tag[pending_tag]
                    break
        elif self.last_spawn_step is not None:
            spawn = self.last_spawn_step
        else:
            return None
        self.subagent_links[tag] = spawn
        return spawn


def _sessions_dir(config_dir: Path | None = None) -> Path:
    """Return the sessions directory, creating it if needed."""
    root = config_dir or CONFIG_DIR
    secure_dir(root)
    d = root / "sessions"
    secure_dir(d)
    return d


def _state_path(session_id: str, suffix: str, config_dir: Path | None = None) -> Path:
    """Return a path confined to sessions, even when called outside hook dispatch."""
    if not valid_session_id(session_id):
        raise ValueError("invalid session_id")
    directory = _sessions_dir(config_dir)
    path = directory / f"{session_id}{suffix}"
    if path.resolve().parent != directory.resolve():
        raise ValueError("session path escapes sessions directory")
    return path


def _session_path(session_id: str, config_dir: Path | None = None) -> Path:
    """Return the file path for a session state file."""
    return _state_path(session_id, ".json", config_dir)


def _lock_path(session_id: str, config_dir: Path | None = None) -> Path:
    """Return the lock file path for a session."""
    return _state_path(session_id, ".lock", config_dir)


def live_sessions(config_dir: Path | None = None) -> dict[str, float]:
    """Every live session on disk and when its state last changed, oldest first.

    A claim -- an ended task awaiting delivery -- is not a live session: its
    file name is not a session id.

    Args:
        config_dir: Override for the config directory (used in tests).

    Returns:
        ``{session_id: mtime}`` in ascending order of ``mtime`` (epoch seconds).
    """
    found: list[tuple[float, str]] = []
    for path in _sessions_dir(config_dir).glob("*.json"):
        if not valid_session_id(path.stem):
            continue
        try:
            found.append((path.stat().st_mtime, path.stem))
        except OSError:
            continue  # it ended while we looked
    return {session_id: mtime for mtime, session_id in sorted(found)}


def last_ended_task_id(session_id: str, config_dir: Path | None = None) -> str | None:
    """Return the task last closed for this session ID, if any."""
    try:
        return _state_path(session_id, ".ended", config_dir).read_text().strip() or None
    except FileNotFoundError:
        return None


# How many times to re-open a lock file that was unlinked out from under us
# before giving up. Each retry needs another process to have unlinked the file
# in the window between our open and our flock, so more than a couple is
# pathological rather than contended.
_LOCK_REVALIDATE_ATTEMPTS = 5


class _FileLock:
    """Context manager for file-based locking via ``fcntl.flock``.

    ``flock`` locks an *open file description*, not a pathname. If another
    process unlinks the lock file while we are waiting on it, we wake up
    holding an exclusive lock on an inode that no longer has a name -- and the
    next process to come along creates a fresh file at that path and locks
    that, so two processes hold "the lock" at once and both enter what they
    believe is a critical section.

    That window is real: ``end_session`` and ``cleanup_stale_sessions`` both
    unlink lock files. So after acquiring, we check that the file we locked is
    still the file at that path, and start over if it is not. Comparing
    ``(st_dev, st_ino)`` of our descriptor against the pathname is what makes
    the lock a lock on the *path* rather than on whichever inode we happened
    to open.
    """

    def __init__(self, lock_file: Path) -> None:
        self._lock_file = lock_file
        self._fd: int | None = None

    def __enter__(self) -> _FileLock:
        secure_dir(self._lock_file.parent)
        for _attempt in range(_LOCK_REVALIDATE_ATTEMPTS):
            fd = secure_open(self._lock_file, os.O_RDWR)
            fcntl.flock(fd, fcntl.LOCK_EX)
            if self._still_current(fd):
                self._fd = fd
                return self
            # Someone unlinked it while we waited. Our lock protects nothing.
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        # Do not fall back to an unvalidated lock. Returning one would hand
        # the caller mutual exclusion it does not have, which is worse than
        # not starting: this guards an audit trail, and two writers inside the
        # same critical section is the failure the revalidation exists to stop.
        # Reaching here needs another process to unlink the path this many
        # times in a row, which is a broken environment, not contention.
        raise OSError(
            f"could not take a stable lock on {self._lock_file}: it was "
            f"replaced {_LOCK_REVALIDATE_ATTEMPTS} times while waiting"
        )

    def _still_current(self, fd: int) -> bool:
        """Return whether *fd* refers to the file currently at the lock path."""
        try:
            held = os.fstat(fd)
            named = os.stat(str(self._lock_file))
        except OSError:
            return False  # unlinked, or unreadable — treat as stale
        return (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino)

    def __exit__(self, *args: Any) -> None:
        if self._fd is not None:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            os.close(self._fd)
            self._fd = None


def _read_state_unlocked(path: Path) -> SessionState | None:
    """Read and parse a session state file. Caller must hold the lock.

    Args:
        path: Path to the session state JSON file.

    Returns:
        The parsed ``SessionState``, or ``None`` if missing/corrupt.
    """
    if not path.exists():
        return None
    try:
        content = path.read_text(encoding="utf-8")
        raw: dict[str, Any] = json.loads(content)
        return SessionState.from_dict(raw)
    except Exception:
        return None


def _write_state_unlocked(state: SessionState, path: Path) -> None:
    """Atomically write a session state file. Caller must hold the lock.

    Uses a temp file + ``os.replace`` so a reader never observes a partial
    write. The lock (held by the caller) serialises concurrent writers.

    Args:
        state: The session state to persist.
        path: Path to the session state JSON file.
    """
    data = json.dumps(
        {f.name: getattr(state, f.name) for f in fields(state)},
        default=str,
    )
    secure_write(path, data)


def load_session(session_id: str, config_dir: Path | None = None) -> SessionState | None:
    """Load session state from disk.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).

    Returns:
        The loaded ``SessionState``, or ``None`` if the file doesn't exist.
    """
    path = _session_path(session_id, config_dir)
    if not path.exists():
        return None
    with _FileLock(_lock_path(session_id, config_dir)):
        return _read_state_unlocked(path)


@contextmanager
def mutate_session(
    session_id: str,
    config_dir: Path | None = None,
    *,
    create_if_missing: bool = True,
) -> Iterator[SessionState]:
    """Load the session state, yield it for mutation, and persist it back.

    One held lock across the read, the mutation, and the write, so a
    concurrent hook either sees the state before the block or after it --
    never a lost update. ``rotate_session_txn`` is the one other writer, and
    it holds the same lock.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).
        create_if_missing: Create a fresh session when none exists on disk.

    Yields:
        The session state, mutated in place and written back on clean exit.

    Raises:
        FileNotFoundError: ``create_if_missing`` is false and no state file
            exists for the session.
    """
    path = _session_path(session_id, config_dir)
    lock = _lock_path(session_id, config_dir)
    with _FileLock(lock):
        state = _read_state_unlocked(path)
        if state is None:
            if not create_if_missing:
                raise FileNotFoundError(f"no session state for {session_id}")
            state = SessionState(session_id=session_id, task_id=str(uuid.uuid4()))
        yield state
        state.last_activity_at = _now_iso()
        _write_state_unlocked(state, path)


def transact_session(
    session_id: str,
    mutator: Callable[[SessionState], None],
    config_dir: Path | None = None,
    *,
    create_if_missing: bool = True,
) -> SessionState:
    """Apply *mutator* to the session under a single held lock, then persist.

    Functional wrapper around :func:`mutate_session` for callers that prefer
    passing a callback over a ``with`` block.

    Args:
        session_id: Claude Code session identifier.
        mutator: Callable invoked with the locked state; mutates it in place.
        config_dir: Override for the config directory (used in tests).
        create_if_missing: Create a fresh session when none exists on disk.

    Returns:
        The persisted ``SessionState``.
    """
    with mutate_session(session_id, config_dir, create_if_missing=create_if_missing) as state:
        mutator(state)
        return state


def create_session(session_id: str, config_dir: Path | None = None) -> SessionState:
    """Create a new session state file with a fresh task_id.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).

    Returns:
        The newly created ``SessionState``.
    """
    state = SessionState(
        session_id=session_id,
        task_id=str(uuid.uuid4()),
    )
    update_session(state, config_dir)
    return state


def update_session(state: SessionState, config_dir: Path | None = None) -> None:
    """Atomically write session state to disk.

    Uses file locking and atomic replace to prevent corruption from
    concurrent hook invocations.

    Args:
        state: The session state to persist.
        config_dir: Override for the config directory (used in tests).
    """
    path = _session_path(state.session_id, config_dir)
    lock = _lock_path(state.session_id, config_dir)
    with _FileLock(lock):
        _write_state_unlocked(state, path)


def end_session(session_id: str, config_dir: Path | None = None) -> SessionState | None:
    """End a session: load state and remove the state file.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).

    Returns:
        The final ``SessionState``, or ``None`` if not found.
    """
    state = load_session(session_id, config_dir)
    if state is None:
        return None

    path = _session_path(session_id, config_dir)
    lock = _lock_path(session_id, config_dir)
    with _FileLock(lock):
        if path.exists():
            path.unlink()
    # The lock file is deliberately left behind. Unlinking it here -- after
    # releasing it -- is what lets a waiter keep the old inode while the next
    # arrival creates and locks a new one at the same path, putting two
    # processes inside the same critical section. `cleanup_stale_sessions`
    # reaps lock files instead, while holding each one.
    return state


def _claim_path(path: Path, task_id: str) -> Path:
    """Return the aside-path a claimed state is renamed to.

    Distinct from ``<session_id>.json`` so :func:`load_session` never sees it,
    but still ``*.json`` under the sessions directory so
    :func:`cleanup_stale_sessions` reaps it if nothing else does.
    """
    return path.with_name(f"{path.stem}.claimed-{task_id}.json")


def _claim_unlocked(
    path: Path,
    max_created_ns: int | None = None,
) -> tuple[SessionState, Path] | None:
    """Rename a session's state aside and return it. Caller must hold the lock.

    Claiming is a **rename, not a delete**. Both properties are needed:

    * *Exclusive* -- exactly one process can rename a given file, so only one
      closer will ever end a task. Reading, ending and deleting as three
      separate steps let two closers end the same task twice, and let the
      trailing delete remove a replacement installed in between.
    The rename is not durability -- the state's steps are the engine's, and
    ``end_task`` goes to the serve before the state is claimed. It is only
    the exclusion.

    A rename failure is not swallowed. It means ownership could not be taken,
    and continuing would end a task another closer may also be ending.

    Args:
        path: The session state file.
        max_created_ns: Refuse to claim a state created after this instant.
            A ``SessionEnd`` that is slow to run -- it has a network flush and
            a 10s host budget -- can arrive after a ``/clear`` has already
            rotated in a replacement. Without this guard it claims and exports
            that replacement, ending a task that just started. Passing the
            instant the caller began means "end the task that existed when I
            was told to end one", which is the actual instruction.

    Returns:
        ``(state, claim_path)``, or ``None`` when there was no state, or when
        the state is newer than *max_created_ns*.
    """
    state = _read_state_unlocked(path)
    if state is None:
        return None
    if max_created_ns is not None and state.created_at_ns > max_created_ns:
        return None
    claim = _claim_path(path, state.task_id)
    secure_write(path.with_suffix(".ended"), state.task_id)
    os.replace(path, claim)
    return state, claim


@contextmanager
def rotate_session_txn(
    session_id: str,
    config_dir: Path | None = None,
) -> Iterator[tuple[SessionState | None, Path | None, SessionState]]:
    """Swap in a fresh task under one held lock.

    Yields ``(outgoing, outgoing_claim, fresh)``. ``/clear`` replaces one task
    with another, and both halves have to be atomic against the parallel hook
    processes that append steps, for two different reasons:

    * The **outgoing** state must be claimed in the same critical section that
      installs the replacement, or a step appended in between lands in a state
      that is then discarded.
    * The **replacement** must be complete -- its ``task.start`` appended --
      before it becomes visible, or a hook queued on the lock appends first and
      becomes step 1 of a task whose lifecycle marker arrives second.

    So the caller initialises *fresh* inside the ``with`` body and it is
    written once, on clean exit, already complete.

    What deliberately happens OUTSIDE this transaction is ending *outgoing*'s
    task on its serve: a network call, this lock has no timeout
    (:class:`_FileLock` blocks), and a hook waiting on it has only the host's
    hook timeout to live. Ending after release costs nothing in correctness:
    a concurrent step either precedes the swap (and belongs to *outgoing*) or
    follows it (and belongs to *fresh*).

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).

    Yields:
        ``(outgoing, outgoing_claim, fresh)``. *outgoing* and *outgoing_claim*
        are ``None`` when there was no prior state. The caller unlinks
        *outgoing_claim* once *outgoing*'s task is ended on the serve.
    """
    path = _session_path(session_id, config_dir)
    lock = _lock_path(session_id, config_dir)
    with _FileLock(lock):
        claimed = _claim_unlocked(path)
        outgoing, claim = claimed if claimed is not None else (None, None)
        fresh = SessionState(session_id=session_id, task_id=str(uuid.uuid4()))
        yield outgoing, claim, fresh
        _write_state_unlocked(fresh, path)


def rotate_session(session_id: str, config_dir: Path | None = None) -> SessionState:
    """Rotate session: replace the current state with a fresh task_id.

    Thin wrapper over :func:`rotate_session_txn` for callers with nothing to
    initialise on the replacement and nothing to end from the outgoing state.
    Discards the outgoing claim immediately -- that state is being dropped,
    not ended on a serve.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).

    Returns:
        The new ``SessionState`` with the fresh task_id.
    """
    with rotate_session_txn(session_id, config_dir) as (_outgoing, claim, fresh):
        result = fresh
    if claim is not None:
        try:
            claim.unlink()
        except OSError:
            pass
    return result


def claim_session(
    session_id: str,
    config_dir: Path | None = None,
    max_created_ns: int | None = None,
) -> tuple[SessionState, Path] | None:
    """Take exclusive ownership of a session's state; return it and its claim.

    See :func:`_claim_unlocked` for why this is a rename rather than a delete:
    it makes exactly one SessionEnd the task's closer. Unlike
    :func:`end_session` it does **not** unlink the lock file: doing that
    after releasing the lock lets a waiter hold the old inode while another
    process creates and locks a new file at the same path, so both believe
    they hold exclusivity. ``cleanup_stale_sessions`` reaps lock files
    instead.

    Args:
        session_id: Claude Code session identifier.
        config_dir: Override for the config directory (used in tests).
        max_created_ns: Refuse to claim a state created after this instant --
            see :func:`_claim_unlocked`.

    Returns:
        ``(state, claim_path)``, or ``None`` when there was no claimable state.
    """
    path = _session_path(session_id, config_dir)
    lock = _lock_path(session_id, config_dir)
    with _FileLock(lock):
        return _claim_unlocked(path, max_created_ns)


def cleanup_stale_sessions(max_age_seconds: int = 86400, config_dir: Path | None = None) -> int:
    """Remove session files older than *max_age_seconds*.

    Args:
        max_age_seconds: Maximum age in seconds before a session is removed.
        config_dir: Override for the config directory (used in tests).

    Returns:
        Number of session files removed.
    """
    sessions_dir = _sessions_dir(config_dir)
    now = time.time()
    removed = 0
    for path in sessions_dir.glob("*.json"):
        try:
            age = now - path.stat().st_mtime
            # A leftover from the version that journaled steps: a claim was
            # the durable copy of a task nobody could deliver. The engine owns
            # the trail now and nothing reads these; sweep them on the session
            # deadline rather than keeping a write-only file for a week.
            if ".claimed-" in path.name or ".recovering-" in path.name:
                if age > max_age_seconds:
                    path.unlink()
                    removed += 1
                continue
            if age > max_age_seconds:
                path.unlink()
                removed += 1
        except OSError:
            continue

    # Lock files are reaped separately, and only while their own lock is held:
    # unlinking one that another process is waiting on is what creates the
    # split-inode hazard _FileLock has to revalidate against. Holding it means
    # no one is mid-transaction, and any waiter re-opens the path afterwards.
    for lock in sessions_dir.glob("*.lock"):
        try:
            if (now - lock.stat().st_mtime) <= max_age_seconds:
                continue
            if lock.with_suffix(".json").exists():
                continue  # its session is still live
            with _FileLock(lock):
                lock.with_suffix(".ended").unlink(missing_ok=True)
                lock.unlink()
        except OSError:
            continue
    return removed
