# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Logging configuration re-exported from kyvvu-engine.

Provides :func:`setup_logging` so callers can import it from the decorator integration
surface without depending on engine internals directly.
"""
from kyvvu_engine import setup_logging  # noqa: F401 — re-export

__all__ = ["setup_logging"]
