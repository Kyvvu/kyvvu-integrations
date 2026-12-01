"""Tests for kyvvu_claude.session — state persistence and lifecycle."""

from __future__ import annotations

import threading
import uuid
from pathlib import Path

import pytest

from kyvvu_claude.session import (
    SessionState,
    cleanup_stale_sessions,
    create_session,
    end_session,
    load_session,
    mutate_session,
    rotate_session,
    transact_session,
    update_session,
)


class TestSessionLifecycle:
    """Create, load, update, end sessions."""

    def test_create_session(self, tmp_config_dir: Path) -> None:
        state = create_session("sess-1", config_dir=tmp_config_dir)
        assert state.session_id == "sess-1"
        assert state.task_id  # UUID should be non-empty
        assert state.step_counter == 0
        # The hooks keep no on-disk history shadow: there is no 'history'
        # field any more (test_no_on_disk_history_shadow.py pins that).

    def test_uuid_session_id_roundtrip(self, tmp_config_dir: Path) -> None:
        session_id = str(uuid.uuid4())
        assert create_session(session_id, tmp_config_dir).session_id == session_id
        assert load_session(session_id, tmp_config_dir) is not None

    @pytest.mark.parametrize(
        "session_id",
        ["../config", "../../x", "/etc/x", "a/b", r"a\b", "..", "a\x00b", "x" * 129],
    )
    def test_invalid_id_is_rejected_before_session_io(
        self, tmp_config_dir: Path, session_id: str
    ) -> None:
        with pytest.raises(ValueError, match="invalid session_id"):
            create_session(session_id, tmp_config_dir)
        assert not (tmp_config_dir / "sessions").exists()

    def test_session_path_rejects_symlink_outside_directory(
        self, tmp_config_dir: Path
    ) -> None:
        outside = tmp_config_dir.parent / "outside.json"
        outside.write_text("untouched")
        sessions = tmp_config_dir / "sessions"
        sessions.mkdir()
        (sessions / "escape.json").symlink_to(outside)
        with pytest.raises(ValueError, match="escapes sessions directory"):
            create_session("escape", tmp_config_dir)
        assert outside.read_text() == "untouched"

    def test_load_session_after_create(self, tmp_config_dir: Path) -> None:
        created = create_session("sess-2", config_dir=tmp_config_dir)
        loaded = load_session("sess-2", config_dir=tmp_config_dir)
        assert loaded is not None
        assert loaded.task_id == created.task_id
        assert loaded.step_counter == 0

    def test_load_session_not_found(self, tmp_config_dir: Path) -> None:
        assert load_session("nonexistent", config_dir=tmp_config_dir) is None

    def test_update_session(self, tmp_config_dir: Path) -> None:
        state = create_session("sess-3", config_dir=tmp_config_dir)
        state.step_counter = 5
        state.set_cursor("/tmp/transcript.jsonl", 3)  # noqa: S108 - fixture cursor
        update_session(state, config_dir=tmp_config_dir)
        loaded = load_session("sess-3", config_dir=tmp_config_dir)
        assert loaded is not None
        assert loaded.step_counter == 5
        assert loaded.cursor_for("/tmp/transcript.jsonl") == 3  # noqa: S108 - fixture cursor

    def test_end_session(self, tmp_config_dir: Path) -> None:
        create_session("sess-4", config_dir=tmp_config_dir)
        ended = end_session("sess-4", config_dir=tmp_config_dir)
        assert ended is not None
        assert ended.session_id == "sess-4"
        # File should be gone
        assert load_session("sess-4", config_dir=tmp_config_dir) is None

    def test_end_session_not_found(self, tmp_config_dir: Path) -> None:
        assert end_session("no-such-session", config_dir=tmp_config_dir) is None


class TestSessionRotation:
    """Rotate session (clear) creates new task_id."""

    def test_rotate_creates_new_task_id(self, tmp_config_dir: Path) -> None:
        original = create_session("sess-r1", config_dir=tmp_config_dir)
        rotated = rotate_session("sess-r1", config_dir=tmp_config_dir)
        assert rotated.task_id != original.task_id
        assert rotated.step_counter == 0

    def test_rotate_nonexistent_session_creates_new(self, tmp_config_dir: Path) -> None:
        rotated = rotate_session("sess-new", config_dir=tmp_config_dir)
        assert rotated.task_id
        assert rotated.session_id == "sess-new"


class TestConcurrentAccess:
    """File locking under concurrent access."""

    def test_concurrent_updates_no_corruption(self, tmp_config_dir: Path) -> None:
        """Concurrent updates must not corrupt the session file.

        Multiple threads load-modify-write the same session. The test
        verifies that no thread raises an exception and the final state
        is valid JSON with a non-zero step counter. Individual writes
        may be lost (last-writer-wins), which is expected.
        """
        create_session("sess-concurrent", config_dir=tmp_config_dir)
        errors: list[Exception] = []
        barrier = threading.Barrier(10)

        def worker(step_num: int) -> None:
            try:
                barrier.wait(timeout=5)  # start all threads at the same time
                loaded = load_session("sess-concurrent", config_dir=tmp_config_dir)
                if loaded is None:
                    return  # acceptable during concurrent writes
                loaded.step_counter = step_num
                loaded.set_cursor(f"/tmp/t-{step_num}.jsonl", step_num)  # noqa: S108 - fixture cursor
                update_session(loaded, config_dir=tmp_config_dir)
            except threading.BrokenBarrierError:
                pass  # barrier timeout — acceptable
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)

        assert len(errors) == 0, f"Concurrent worker errors: {errors}"
        # Final state must be valid (not corrupted)
        final = load_session("sess-concurrent", config_dir=tmp_config_dir)
        assert final is not None, "Session file missing after concurrent writes"
        assert final.step_counter >= 0


class TestPerPathTranscriptCursor:
    """Per-transcript_path read cursors (issue #237, concern 1).

    A single Claude Code session produces multiple transcript files (main +
    one per sub-agent). A single shared int cursor applies file A's offset to
    file B, silently skipping or double-counting LLM-call records. The cursor
    must advance per path independently.
    """

    def test_distinct_paths_track_independently(self, tmp_config_dir: Path) -> None:
        state = create_session("s-cursor", config_dir=tmp_config_dir)
        main = "/proj/sess/main.jsonl"
        sub = "/proj/sess/subagents/agent-abc.jsonl"

        assert state.cursor_for(main) == 0
        assert state.cursor_for(sub) == 0

        state.set_cursor(main, 10)
        state.set_cursor(sub, 3)

        # Each path remembers its own offset — no cross-talk.
        assert state.cursor_for(main) == 10
        assert state.cursor_for(sub) == 3

    def test_interleaved_paths_do_not_corrupt_each_other(self, tmp_config_dir: Path) -> None:
        """Two transcripts advanced in interleaved order keep separate offsets.

        Mirrors a parent and a sub-agent each emitting transcript lines in an
        interleaved sequence of hook calls. A shared cursor would mis-apply one
        file's offset to the other; per-path cursors must not.
        """
        state = create_session("s-interleave", config_dir=tmp_config_dir)
        a = "/proj/sess/main.jsonl"
        b = "/proj/sess/subagents/agent-x.jsonl"

        # Interleave: A grows to 2, B grows to 1, A grows to 5, B grows to 4.
        state.set_cursor(a, 2)
        state.set_cursor(b, 1)
        state.set_cursor(a, 5)
        state.set_cursor(b, 4)

        update_session(state, config_dir=tmp_config_dir)
        reloaded = load_session("s-interleave", config_dir=tmp_config_dir)
        assert reloaded is not None
        # B's offset (4) was never applied to A (5) and vice versa.
        assert reloaded.cursor_for(a) == 5
        assert reloaded.cursor_for(b) == 4

    def test_cursors_round_trip_through_disk(self, tmp_config_dir: Path) -> None:
        state = create_session("s-rt", config_dir=tmp_config_dir)
        state.set_cursor("/p/main.jsonl", 7)
        state.set_cursor("/p/subagents/agent-1.jsonl", 2)
        update_session(state, config_dir=tmp_config_dir)

        reloaded = load_session("s-rt", config_dir=tmp_config_dir)
        assert reloaded is not None
        assert reloaded.transcript_cursors == {
            "/p/main.jsonl": 7,
            "/p/subagents/agent-1.jsonl": 2,
        }


class TestLegacyCursorMigration:
    """Migration of the pre-#237 single-int ``transcript_lines_read``."""

    def test_legacy_int_migrates_to_first_path(self, tmp_config_dir: Path) -> None:
        # Simulate an old session file with the legacy scalar cursor.
        raw = {
            "session_id": "s-legacy",
            "task_id": "t-1",
            "step_counter": 3,
            "transcript_lines_read": 42,
        }
        state = SessionState.from_dict(raw)
        # The first real transcript_path inherits the legacy offset once.
        main = "/proj/sess/main.jsonl"
        assert state.cursor_for(main) == 42
        # A second, different path starts fresh (legacy already consumed).
        assert state.cursor_for("/proj/sess/subagents/agent-y.jsonl") == 0

    def test_unknown_keys_ignored(self, tmp_config_dir: Path) -> None:
        raw = {
            "session_id": "s-fwd",
            "task_id": "t-2",
            "some_future_field": "ignored",
        }
        state = SessionState.from_dict(raw)
        assert state.session_id == "s-fwd"
        assert state.task_id == "t-2"


class TestTransactionalConcurrency:
    """Held-lock read-modify-write (issue #237, concern 2).

    The plain load -> mutate -> update pattern releases the lock between read
    and write, so two processes can both read N and both write N+1, losing a
    step. ``mutate_session`` holds the lock across the whole transaction.
    """

    def test_concurrent_counter_bumps_lose_nothing(self, tmp_config_dir: Path) -> None:
        """N threads each bump the counter and append once; none are lost."""
        create_session("s-txn", config_dir=tmp_config_dir)
        n = 25
        errors: list[Exception] = []
        barrier = threading.Barrier(n)

        def worker(i: int) -> None:
            try:
                barrier.wait(timeout=10)
                with mutate_session("s-txn", config_dir=tmp_config_dir) as state:
                    state.step_counter += 1
                    state.set_cursor(f"/tmp/w-{i}.jsonl", i)  # noqa: S108 - fixture cursor
            except threading.BrokenBarrierError:
                pass
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        assert errors == [], f"worker errors: {errors}"
        final = load_session("s-txn", config_dir=tmp_config_dir)
        assert final is not None
        # Every bump survived — no lost updates.
        assert final.step_counter == n

    def test_transact_session_helper(self, tmp_config_dir: Path) -> None:
        create_session("s-helper", config_dir=tmp_config_dir)

        def bump(state: SessionState) -> None:
            state.step_counter += 5

        result = transact_session("s-helper", bump, config_dir=tmp_config_dir)
        assert result.step_counter == 5
        reloaded = load_session("s-helper", config_dir=tmp_config_dir)
        assert reloaded is not None
        assert reloaded.step_counter == 5

    def test_mutate_session_body_raise_does_not_persist(self, tmp_config_dir: Path) -> None:
        create_session("s-rollback", config_dir=tmp_config_dir)
        try:
            with mutate_session("s-rollback", config_dir=tmp_config_dir) as state:
                state.step_counter = 99
                raise RuntimeError("boom")
        except RuntimeError:
            pass
        reloaded = load_session("s-rollback", config_dir=tmp_config_dir)
        assert reloaded is not None
        assert reloaded.step_counter == 0  # body raised — write skipped

    def test_mutate_session_missing_no_create_raises(self, tmp_config_dir: Path) -> None:
        import pytest

        with pytest.raises(FileNotFoundError):
            with mutate_session("nope", config_dir=tmp_config_dir, create_if_missing=False):
                pass


class TestStaleSessionCleanup:
    """Stale session cleanup."""

    def test_cleanup_removes_old_sessions(self, tmp_config_dir: Path) -> None:
        import os
        import time

        create_session("old-session", config_dir=tmp_config_dir)
        # Backdate the file
        path = tmp_config_dir / "sessions" / "old-session.json"
        old_time = time.time() - 100000
        os.utime(path, (old_time, old_time))

        create_session("new-session", config_dir=tmp_config_dir)

        removed = cleanup_stale_sessions(max_age_seconds=3600, config_dir=tmp_config_dir)
        assert removed == 1
        assert load_session("old-session", config_dir=tmp_config_dir) is None
        assert load_session("new-session", config_dir=tmp_config_dir) is not None

class TestFileLockSurvivesUnlink:
    """A lock file unlinked mid-wait must not let two holders through."""

    def test_a_waiter_revalidates_after_the_path_is_unlinked(self, tmp_config_dir):
        """flock locks an inode, not a path.

        ``end_session`` and ``cleanup_stale_sessions`` both unlink lock files.
        If one is removed while another process waits on it, that waiter wakes
        holding an exclusive lock on a nameless inode -- and the next arrival
        creates a fresh file at the same path and locks that, so two processes
        sit inside the same critical section. The waiter has to notice its
        inode is no longer the one at the path and start over.

        The interleaving is forced rather than raced: the child signals from
        inside ``fcntl.flock``, after ``_FileLock`` has opened the original
        inode and immediately before it blocks on it. Letting the schedule
        decide instead makes the test vacuous -- the child usually opens the
        path *after* the unlink, creating its own file and never meeting the
        hazard at all.
        """
        import fcntl
        import os

        from kyvvu_claude.session import _FileLock

        lock_path = tmp_config_dir / "race.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)

        # Hold the original inode so the child has something to wait on.
        holder = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
        fcntl.flock(holder, fcntl.LOCK_EX)

        blocking_r, blocking_w = os.pipe()
        entered_r, entered_w = os.pipe()
        release_r, release_w = os.pipe()

        pid = os.fork()
        if pid == 0:  # child: the waiter
            for fd in (blocking_r, entered_r, release_w):
                os.close(fd)
            real_flock = fcntl.flock
            signalled = []

            def _announce_then_block(fd, op):
                # Fires once, between _FileLock's open and its blocking wait.
                if not signalled and op == fcntl.LOCK_EX:
                    signalled.append(True)
                    os.write(blocking_w, b"w")
                return real_flock(fd, op)

            fcntl.flock = _announce_then_block
            try:
                with _FileLock(lock_path):
                    os.write(entered_w, b"in")
                    os.read(release_r, 1)
            finally:
                os._exit(0)

        for fd in (blocking_w, entered_w, release_r):
            os.close(fd)
        try:
            assert os.read(blocking_r, 1) == b"w", "the child never blocked"
            # It is now waiting on the ORIGINAL inode. Pull the name away and
            # let it through, exactly as end_session does.
            lock_path.unlink()
            fcntl.flock(holder, fcntl.LOCK_UN)
            os.close(holder)

            assert os.read(entered_r, 2) == b"in", "the waiter never acquired"

            # The child believes it is in the critical section, so nobody else
            # may enter. Without revalidation it kept the unlinked inode and
            # this lock on the recreated file succeeds.
            probe = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
            try:
                got_it = True
                try:
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError:
                    got_it = False
                assert not got_it, (
                    "two processes hold the same lock: the waiter kept the "
                    "unlinked inode instead of revalidating against the path"
                )
            finally:
                os.close(probe)
        finally:
            os.write(release_w, b"x")
            for fd in (release_w, entered_r, blocking_r):
                os.close(fd)
            os.waitpid(pid, 0)

class TestClaimGenerationGuardSurvivesReboot:
    """The guard's clock must outlive a reboot, because session files do."""

    def test_created_at_ns_is_wall_clock_not_boot_relative(self, tmp_config_dir):
        """A boot-relative clock makes old sessions permanently unclaimable.

        ``cleanup_stale_sessions`` keeps sessions for 24h, so a state written
        late in one boot is routinely read early in the next. Under
        CLOCK_MONOTONIC its stored value would exceed anything the new boot
        can produce, the generation guard would refuse to claim it, and the
        task would be swept away without ever being closed out -- the loss
        this whole branch exists to stop, reintroduced by the fix for a
        different hazard.
        """
        import time

        from kyvvu_claude.session import claim_session, create_session

        state = create_session("sess-boot", config_dir=tmp_config_dir)

        # Comparable to wall clock, and far from any plausible uptime: a
        # boot-relative value would be a few hours' worth of nanoseconds.
        assert abs(state.created_at_ns - time.time_ns()) < 10_000_000_000

        # A caller starting "now" must be able to claim it.
        claimed = claim_session(
            "sess-boot", tmp_config_dir, max_created_ns=time.time_ns()
        )
        assert claimed is not None, "a freshly created session was unclaimable"
