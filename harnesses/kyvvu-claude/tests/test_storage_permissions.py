"""POSIX permissions for the complete local Claude state tree."""

from __future__ import annotations

import os
import shutil
import socket
import stat
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest
from kyvvu_engine.io.disk_cache import write_disk_cache

from kyvvu_claude import config, policy_cache, session, session_log
from kyvvu_claude.cli import app
from kyvvu_claude.config import SIDECAR_SOCKET_NAME
from kyvvu_claude.secure_storage import permission_problems, secure_tree
from tests.plain_runner import PlainCliRunner


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes required")
def test_full_session_tree_is_private_with_umask_022(tmp_path: Path) -> None:
    root = tmp_path / ".kyvvu-claude"
    sessions = root / "sessions"
    root.mkdir(mode=0o755)
    sessions.mkdir(mode=0o755)
    os.chmod(root, 0o755)  # noqa: S103 - test deliberately starts with permissive permissions
    os.chmod(sessions, 0o755)  # noqa: S103 - test deliberately starts with permissive permissions
    log = root / "session.log"
    log.write_text("older entry\n")
    lock = sessions / "sess.lock"
    lock.write_text("")
    os.chmod(log, 0o644)
    os.chmod(lock, 0o644)
    stale = sessions / "older.json"
    stale.write_text("{}")
    backup = root / "session.log.1"
    backup.write_text("older session\n")
    os.chmod(stale, 0o644)
    os.chmod(backup, 0o644)

    old_umask = os.umask(0o022)
    try:
        # SessionStart repairs state from earlier releases.
        secure_tree(root, sidecar_socket=root / SIDECAR_SOCKET_NAME)
        config.save(config.Config(), config_dir=root)
        policy_cache.write([], config_dir=root)
        write_disk_cache(str(root / "policy_cache.json"), [])
        policy_cache.write([], config_dir=root)
        session.create_session("sess", config_dir=root)
        session_log.rotate(log)
        session_log.log_session_event("task_start", "test", log)
    finally:
        os.umask(old_umask)

    assert permission_problems(root) == []
    assert {p.name for p in root.iterdir()} >= {
        "config.json", "policy_cache.json",
        "session.log", "session.log.1", "sessions",
    }
    assert stat.S_IMODE(lock.stat().st_mode) == 0o600


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes required")
def test_status_reports_insecure_path(tmp_path: Path) -> None:
    root = tmp_path / ".kyvvu-claude"
    root.mkdir(mode=0o755)
    os.chmod(root, 0o755)  # noqa: S103 - test deliberately starts with permissive permissions
    bad = root / "session.log"
    bad.write_text("entry\n")
    os.chmod(bad, 0o644)

    with (
        patch("kyvvu_claude.cli.config_mod.CONFIG_DIR", root),
        patch("kyvvu_claude.cli.config_mod.load", return_value=config.Config()),
        patch("kyvvu_claude.cli._load_policy_cache", return_value=[]),
        patch("kyvvu_claude.cli.Path.home", return_value=tmp_path),
    ):
        result = PlainCliRunner().invoke(app, ["status"])

    assert result.exit_code == 1  # No Claude hooks in this isolated home.
    assert "insecure path" in result.output
    assert "session.log" in result.output


def _bind_socket(path: Path) -> socket.socket:
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    listener.bind(str(path))
    return listener


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes required")
def test_the_sidecar_socket_is_private_and_the_only_socket_accepted() -> None:
    """The tree holds the sidecar's socket; any other socket is refused.

    SessionStart hardens the config directory, where the sidecar binds. Its
    socket is made 0600 like a file; a socket under any other name is not
    something this integration put there, so it is refused like a FIFO.
    """
    root = Path(tempfile.mkdtemp(dir="/tmp", prefix="kvs-"))  # noqa: S108 - AF_UNIX length cap
    listeners: list[socket.socket] = []
    try:
        listeners.append(_bind_socket(root / SIDECAR_SOCKET_NAME))
        os.chmod(root / SIDECAR_SOCKET_NAME, 0o666)  # noqa: S103 - starts permissive on purpose
        secure_tree(root, sidecar_socket=root / SIDECAR_SOCKET_NAME)
        assert permission_problems(root) == []

        listeners.append(_bind_socket(root / "sessions.sock"))
        with pytest.raises(OSError, match="sessions.sock"):
            secure_tree(root, sidecar_socket=root / SIDECAR_SOCKET_NAME)
    finally:
        for listener in listeners:
            listener.close()
        shutil.rmtree(root)
