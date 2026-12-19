"""Durable serve identity and clean-stop facts. No engine history is persisted."""

from __future__ import annotations

import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from kyvvu_claude.secure_storage import secure_write


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"invalid serve record: {path}")
    return value


def write(path: Path, value: dict[str, Any]) -> None:
    secure_write(path, json.dumps(value), durable=True)


def process_identity(pid: int) -> dict[str, Any] | None:
    """Linux boot id + kernel start ticks; macOS ps start time (one second resolution)."""
    try:
        if sys.platform.startswith("linux"):
            stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            if stat[0] == "Z":
                return None
            return dict(pid=pid, start=stat[19], boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip())
        result = subprocess.run(  # noqa: S603 - fixed executable, integer pid
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            check=False,
        )
        start = result.stdout.strip()
        return dict(pid=pid, start=start, boot=None) if result.returncode == 0 and start else None
    except (OSError, ValueError, IndexError):
        return None


def matches(identity: dict[str, Any] | None) -> bool:
    return bool(identity and process_identity(int(identity["pid"])) == identity)


def checked(path: Path) -> dict[str, Any] | None:
    """Caller holds the lifecycle lock. A lost generation can never start again."""
    record = read(path)
    if record and record["state"] in {"starting", "running"}:
        identity = record.get("process")
        starting = record["state"] == "starting" and identity is None and matches(record.get("claimant"))
        if not matches(identity) and not starting:
            record.update(state="lost", lost_at=now(),
                          reason="kyvvu-serve is gone (crash, reboot, or process identity mismatch)")
            write(path, record)
    return record


def mark_lost(paths: Any, generation: str, reason: str) -> None:
    """Caller holds the lifecycle lock; never rewrite a successor."""
    record = read(paths.lifecycle)
    if record and record['generation'] == generation and record['state'] in {'starting', 'running'}:
        record.update(state='lost', lost_at=now(), reason=reason)
        write(paths.lifecycle, record)


def mark_stopped_clean(paths: Any, generation: str, *, empty: bool, session_ended: bool = False) -> None:
    """Publish only a stop fact, decided under the engine task lock."""
    record = read(paths.lifecycle)
    if (record is None or record['generation'] != generation
            or record['state'] not in {'starting', 'running'}):
        return
    record.update(state='stopped-clean', empty=empty, session_ended=session_ended, stopped_at=now())
    write(paths.lifecycle, record)
