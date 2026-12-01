"""Private POSIX storage for files owned by the Claude integration."""

from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path


def secure_dir(path: Path) -> None:
    """Create a private directory or remove group/other access from one."""
    if path.is_symlink():
        raise OSError(f"private state directory is a symlink: {path}")
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise OSError(f"private state directory is a symlink: {path}")
    mode = stat.S_IMODE(path.stat().st_mode)
    private_mode = mode & ~0o077
    if private_mode != mode:
        path.chmod(private_mode)


def secure_write(path: Path, data: str, *, durable: bool = False) -> None:
    """Atomically replace a private file; optionally sync data and rename to disk."""
    secure_dir(path.parent)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data)
            if durable:
                stream.flush()
                os.fsync(stream.fileno())
        os.replace(tmp, path)
        if durable:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise


def secure_open(path: Path, flags: int) -> int:
    """Open a regular file with mode 0600, including an existing file."""
    secure_dir(path.parent)
    fd = os.open(path, flags | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"not a regular file: {path}")
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return fd


def secure_tree(root: Path, *, sidecar_socket: Path) -> None:
    """Tighten state left by older versions before a new session starts.

    Regular files, and the one known socket -- *sidecar_socket*, the retired
    resident sidecar's, left behind by an earlier release beside the config
    and the token -- are made 0600; anything else (a symlink, a FIFO, a
    device, any other socket) is refused. The live per-session ``kyvvu-serve``
    sockets (#1043) no longer live here: they bind under the per-user runtime
    dir (``serve_process._runtime_socket_dir``), whose short path keeps them
    inside the AF_UNIX cap a deep state dir could overrun.
    """
    secure_dir(root)
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            private_mode = stat.S_IMODE(mode) & ~0o077
            if private_mode != stat.S_IMODE(mode):
                path.chmod(private_mode)
        elif stat.S_ISREG(mode) or (stat.S_ISSOCK(mode) and path == sidecar_socket):
            path.chmod(0o600)
        else:
            raise OSError(f"unsupported entry in private state directory: {path}")


def permission_problems(root: Path) -> list[str]:
    """Describe non-private entries without following symlinks."""
    if not root.exists() and not root.is_symlink():
        return []
    problems: list[str] = []
    paths = [root]
    if root.is_dir() and not root.is_symlink():
        paths.extend(root.rglob("*"))
    for path in paths:
        mode = path.lstat().st_mode
        expected = 0o700 if stat.S_ISDIR(mode) else 0o600
        if stat.S_ISLNK(mode) or stat.S_IMODE(mode) != expected:
            problems.append(f"{path}: expected {expected:04o}, found {stat.S_IMODE(mode):04o}")
    return problems
