"""The hook path stays a stdlib-only client of the session's ``kyvvu-serve``.

The per-session design puts the one engine in the per-session ``kyvvu-serve``
process; the hooks are short-lived AAG emitters that talk to it over a Unix
socket. The hook's price is paid on every tool call's critical path, so the
hook path must never drag the serving framework back in: ``fastapi`` and
``uvicorn`` belong to the serve process alone. A console script -- what
Claude Code actually spawns per hook event -- is the honest boundary, so
each of these runs the real entry point in a fresh interpreter and asks its
module table what got imported.
"""

from __future__ import annotations

import subprocess
import sys

_WEB_FRAMEWORKS = ("fastapi", "uvicorn")

#: A hook is on a tool call's critical path; an import-time regression that
#: also hangs must fail the test at a bound, not run on. Far above any
#: legitimate interpreter start.
_SUBPROCESS_SECONDS = 60

_IMPORT_CHECK = (
    "import kyvvu_claude.hook_entry, sys; "
    "bad = [name for name in sys.modules if name.split('.', 1)[0] in %(frameworks)r]; "
    "assert not bad, f'the hook entry imported a web framework: {bad}'; "
    "kyvvu_claude.hook_entry.main(); "
    "bad = [name for name in sys.modules if name.split('.', 1)[0] in %(frameworks)r]; "
    "assert not bad, f'a hook event pulled in a web framework: {bad}'"
    % {"frameworks": _WEB_FRAMEWORKS}
)


def _run_hook_console_script(event_json: str) -> subprocess.CompletedProcess[str]:
    """Run the hook's console entry on one event, in a fresh interpreter."""
    return subprocess.run(  # noqa: S603 - fixed interpreter and arguments; no shell
        [sys.executable, "-c", _IMPORT_CHECK],
        input=event_json,
        capture_output=True,
        text=True,
        timeout=_SUBPROCESS_SECONDS,
    )


def test_the_hook_entry_imports_no_web_framework() -> None:
    """Importing the hook console script pulls in neither fastapi nor uvicorn,
    and dispatching one hook event does not pull one in lazily either."""
    result = _run_hook_console_script('{"hook_event_name": "UnknownEvent", "session_id": "s-1"}')
    assert result.returncode == 0, (
        f"the hook path imports a serving framework "
        f"(exit {result.returncode}):\nstdout: {result.stdout}\nstderr: {result.stderr}"
    )
