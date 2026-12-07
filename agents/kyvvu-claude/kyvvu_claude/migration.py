"""Move per-user state left by releases before the state-directory migration into the current directory.

Those releases kept everything under ``~/.kyvvu-claude``; it now lives under
``~/.kyvvu/integrations/claude-code`` (``config.CONFIG_DIR``).
"""

from __future__ import annotations

import contextlib
import shutil
from pathlib import Path

from kyvvu_claude.secure_storage import secure_dir


def migrate_legacy_state(legacy_dir: Path, target_dir: Path) -> None:
    """Move every file under *legacy_dir* to the same place under *target_dir*.

    Files arrive with their bytes unchanged and mode ``0600``, in ``0700``
    directories. Each file is moved, not copied, so it is in exactly one of
    the two places and a rerun after a crash moves only what is left. A file
    the new directory already holds is newer than its legacy copy and wins;
    the legacy copy is left where it is. Emptied legacy directories go.

    Args:
        legacy_dir: The retired state directory; nothing happens without it.
        target_dir: The current state directory.
    """
    if legacy_dir.is_symlink() or not legacy_dir.is_dir():
        return
    secure_dir(target_dir)
    # Sorted, so every directory is created before the files inside it.
    for source in sorted(legacy_dir.rglob("*")):
        destination = target_dir / source.relative_to(legacy_dir)
        if source.is_symlink():
            continue
        if source.is_dir():
            secure_dir(destination)
        elif source.is_file() and not destination.exists():
            shutil.move(source, destination)
            destination.chmod(0o600)
    _remove_empty_dirs(legacy_dir)


def _remove_empty_dirs(root: Path) -> None:
    """Remove *root* and the directories under it that hold nothing."""
    # Reverse-sorted, so every directory comes before its parent.
    for directory in sorted(root.rglob("*"), reverse=True) + [root]:
        if directory.is_dir() and not directory.is_symlink():
            with contextlib.suppress(OSError):
                directory.rmdir()
