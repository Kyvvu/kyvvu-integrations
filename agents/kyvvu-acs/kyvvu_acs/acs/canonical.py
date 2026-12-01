# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""JCS (RFC 8785) canonicalisation.

A thin wrapper over the ``rfc8785`` dependency so the rest of the wire layer
references one name. Every signature and every chain hash is computed over the
JCS canonical form of a JSON value, so there is exactly one place that decides
what "canonical" means.
"""

from __future__ import annotations

from typing import Any

import rfc8785


def canonicalize(value: Any) -> bytes:
    """Return the RFC 8785 (JCS) canonical UTF-8 bytes of a JSON value.

    Args:
        value: Any JSON-serialisable value (dict/list/str/number/bool/None).

    Returns:
        The canonical serialisation as UTF-8 bytes.

    Raises:
        rfc8785.CanonicalizationError: If *value* is not JSON-canonicalisable.
    """
    out: bytes = rfc8785.dumps(value)
    return out
