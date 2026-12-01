"""A CLI runner whose captured output carries no ANSI styling.

WHY THIS EXISTS. The CLI renders through rich, which emits SGR escape codes
around a styled run when it believes the terminal can show them. Those codes
land INSIDE the sentences these tests assert on::

    '\\x1b[1mkyvvu-claude status\\x1b[0m\\n\\n  Initialized: ...'

so ``"kyvvu-claude status" in result.output`` is no longer a contiguous
substring and fails -- even though the text on screen is exactly right.

That split the suite by environment. CI has no capable ``TERM``, rich emits
plain text, and the tests passed; a developer's terminal is capable, so the
same tests failed. ``make test`` was green in one place and red in the other,
for a difference in nothing the tests are about.

STRIPPING RATHER THAN PINNING ``TERM=dumb`` for the suite. These tests assert
WHAT THE COMMAND SAYS, and styling is presentation. Forcing the environment
would fix the symptom by making every machine pretend to be CI, and would
leave the assertions sensitive to something they do not mean to test.

The same class lives in ``kyvvu-sdk/tests/cli/test_try_cmd.py``. It is copied
rather than shared because these are two separately published packages, and a
test helper reaching across that boundary would be a dependency neither
declares.

Google Python Style Guide compliant.
"""

from __future__ import annotations

import re
from typing import Any

from typer.testing import CliRunner

#: One SGR escape sequence -- what rich emits around a styled run.
_SGR = re.compile(rb"\x1b\[[0-9;]*m")


class PlainCliRunner(CliRunner):
    """A ``CliRunner`` that removes styling from what it captured."""

    def invoke(self, *args: Any, **kwargs: Any) -> Any:
        """Invoke as usual, then strip SGR sequences from the buffers.

        Args:
            *args: Passed through to ``CliRunner.invoke``.
            **kwargs: Passed through to ``CliRunner.invoke``.

        Returns:
            The result, with its captured bytes unstyled.
        """
        result = super().invoke(*args, **kwargs)
        # click 8.5 keeps three separate buffers; older versions keep fewer,
        # and asking for one that was not captured raises rather than
        # returning None -- so each is handled only if it is really there.
        for attr in ("stdout_bytes", "stderr_bytes", "output_bytes"):
            try:
                raw = getattr(result, attr)
            except (AttributeError, ValueError):
                continue
            if raw:
                setattr(result, attr, _SGR.sub(b"", raw))
        return result
