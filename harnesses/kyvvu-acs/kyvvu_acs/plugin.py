# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""``kyvvu acs`` commands and harness integration diagnostics.

Exports the ``app`` the ``kyvvu.cli_plugins`` protocol requires (so
``kyvvu acs serve`` appears under the host ``kyvvu`` CLI), plus the optional
``status()`` / ``doctor()`` the host reads for ``kyvvu status`` / ``kyvvu
doctor``. All three come from :mod:`kyvvu_acs.cli`.
"""

from __future__ import annotations

from kyvvu_acs.cli import app as app
from kyvvu_acs.cli import doctor as doctor
from kyvvu_acs.cli import status as status

__all__ = ["app", "status", "doctor"]

kind = 'harness'
install_hint = 'uv tool install kyvvu-acs'
