# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The hard architectural rule, tested by what gets imported, not by source text.

Two directions, each run in a pristine subprocess:

* every module under ``kyvvu_acs.acs`` loads no other ``kyvvu_acs`` module and no
  ``kyvvu_engine`` / ``kyvvu_templates`` — that is what keeps the wire layer
  liftable upstream as a standalone Guardian;
* ``kyvvu_acs.mapping`` loads neither ``kyvvu_acs.acs.server`` nor
  ``kyvvu_acs.guardian`` — the mapper runs one way, toward the engine.
"""

from __future__ import annotations

import subprocess
import sys


def _run(code: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603 — fixed argv, our own code string
        [sys.executable, "-c", code], capture_output=True, text=True,
    )


def test_acs_imports_nothing_else_kyvvu() -> None:
    """Importing every ``kyvvu_acs.acs`` module loads no other kyvvu package."""
    code = (
        "import importlib, pkgutil, sys\n"
        "import kyvvu_acs.acs as pkg\n"
        "for info in pkgutil.walk_packages(pkg.__path__, pkg.__name__ + '.'):\n"
        "    importlib.import_module(info.name)\n"
        # Importing a subpackage runs the parent kyvvu_acs __init__, which reads
        # kyvvu_acs.__version__ (data) — both are allowed. Everything else under
        # kyvvu_acs outside kyvvu_acs.acs is a layer violation.
        "allowed = {'kyvvu_acs', 'kyvvu_acs.__version__'}\n"
        "bad = [m for m in sys.modules if (\n"
        "    m == 'kyvvu_engine' or m.startswith('kyvvu_engine.')\n"
        "    or m == 'kyvvu_templates' or m.startswith('kyvvu_templates.')\n"
        "    or (m.startswith('kyvvu_acs')\n"
        "        and not m.startswith('kyvvu_acs.acs') and m not in allowed)\n"
        ")]\n"
        "assert not bad, bad\n"
        "print('clean')\n"
    )
    result = _run(code)
    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "clean" in result.stdout


def test_mapping_imports_neither_server_nor_guardian() -> None:
    """Importing ``kyvvu_acs.mapping`` loads neither acs.server nor guardian."""
    code = (
        "import sys\n"
        "import kyvvu_acs.mapping  # noqa: F401\n"
        "bad = [m for m in sys.modules if m in ('kyvvu_acs.acs.server', 'kyvvu_acs.guardian')]\n"
        "assert not bad, bad\n"
        "print('clean')\n"
    )
    result = _run(code)
    assert result.returncode == 0, f"stdout={result.stdout!r} stderr={result.stderr!r}"
    assert "clean" in result.stdout
