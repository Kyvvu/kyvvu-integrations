"""Removal of the retired per-user resident Claude service.

The per-session design uses one ``kyvvu-serve`` per Claude session -- started at
SessionStart, stopped at SessionEnd -- the owner of the engine runner, so the
per-user launchd/systemd service an earlier release installed is retired and
this package installs no service at all. What is left here is the upgrade
path: ``kyvvu-claude setup`` calls :func:`stop_and_uninstall`, which unloads
and deletes a leftover ``com.kyvvu.claude.sidecar`` launchd plist or
``kyvvu-claude-sidecar.service`` systemd unit, best effort. A machine that
never had the service is left exactly as it was: not one service-manager
call.

All subprocesses go through :data:`_run`, which tests replace with a
recorder.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path
from typing import Sequence

#: launchd/systemd label of the retired service, as earlier releases wrote it.
SERVICE_LABEL = "com.kyvvu.claude.sidecar"

#: The systemd unit name of the retired service (unit names cannot carry the
#: reverse-DNS dots as a type).
SYSTEMD_UNIT_NAME = "kyvvu-claude-sidecar.service"


class ServiceError(RuntimeError):
    """A service-manager command failed, or none is available for this OS."""


#: The single place a subprocess is run. Tests replace it with a recorder so no
#: real ``launchctl`` / ``systemctl`` call is made.
def _run(argv: Sequence[str], *, check: bool = True) -> subprocess.CompletedProcess[str]:
    """Run *argv*, capturing output; raise :class:`ServiceError` on failure.

    Args:
        argv: The command and its arguments.
        check: Raise on a non-zero exit when ``True``; otherwise return the
            completed process for the caller to inspect.

    Returns:
        The completed process.

    Raises:
        ServiceError: When *check* is set and the command exits non-zero, or
            the executable is missing.
    """
    try:
        proc = subprocess.run(  # noqa: S603 - fixed argv, no shell, no user string
            list(argv),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:  # pragma: no cover - manager binary absent
        raise ServiceError(f"could not run {argv[0]!r}: {exc}") from exc
    if check and proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise ServiceError(f"{' '.join(argv)} failed ({proc.returncode}): {detail}")
    return proc


def stop_and_uninstall() -> None:
    """Unload and delete the retired per-user service, when one is installed.

    Detection is the unit file: a manager call made for a service that was
    never installed would only error, so a machine with no plist and no unit
    file sees no service-manager call at all. Both files are handled wherever
    they exist, because the file -- not the current OS -- decides what an
    earlier release left behind. Every manager call is best effort
    (``check=False``): a half-removed service must not keep the rest of the
    removal, or the setup it runs inside, from completing.
    """
    plist = Path.home() / "Library" / "LaunchAgents" / f"{SERVICE_LABEL}.plist"
    if plist.exists():
        _run(["launchctl", "bootout", f"gui/{os.getuid()}/{SERVICE_LABEL}"], check=False)
        plist.unlink(missing_ok=True)
    unit = Path.home() / ".config" / "systemd" / "user" / SYSTEMD_UNIT_NAME
    if unit.exists():
        _run(["systemctl", "--user", "disable", "--now", SYSTEMD_UNIT_NAME], check=False)
        unit.unlink(missing_ok=True)
