# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Module-level ContextVar for active task tracking.

Kept in a dedicated module to avoid circular imports between
core.py (which sets the var) and decorators.py (which reads it).
"""
from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

_current_task_id: ContextVar[Optional[str]] = ContextVar(
    "kyvvu_task_id", default=None
)

_active_tools: ContextVar[tuple[tuple[str, str], ...]] = ContextVar(
    "kyvvu_active_tools", default=()
)
"""The framework tools currently running under a callback handler.

A stack of ``(tool_name, run_id)``, innermost last. A handler pushes on a tool's
start callback and pops on its end or error callback. ``@kv.step`` reads the
innermost entry and refuses to run under a function of the same name (#585):
the handler already records that tool, so a second record for one call is never
wanted. A ContextVar, so it only reaches code running in the context the
callback ran in.
"""
