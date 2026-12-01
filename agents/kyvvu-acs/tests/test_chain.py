# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The ACS audit chain: §8.2 formula and independent recomputation."""

from __future__ import annotations

import hashlib

import pytest

from kyvvu_acs.acs.canonical import canonicalize
from kyvvu_acs.acs.chain import ContextEntry, SessionChain, request_hash
from kyvvu_acs.acs.envelope import AcsError, AcsErrorCode


def _recompute(entry: ContextEntry) -> str:
    """Recompute an entry_hash independently, straight from the §8.2 formula."""
    content = {"entry_id": entry.entry_id, "step_id": entry.step_id, "step_type": entry.step_type}
    if entry.request_hash is not None:
        content["request_hash"] = entry.request_hash
    if entry.timestamp is not None:
        content["timestamp"] = entry.timestamp
    content_bytes = canonicalize(content)
    prev = bytes.fromhex(entry.previous_hash) if entry.previous_hash else b""
    return hashlib.sha256(content_bytes + prev).hexdigest()


def test_first_entry_uses_empty_prev() -> None:
    """The first entry hashes with an empty previous-hash byte string."""
    chain = SessionChain()
    entry = chain.append("s1", "r1", "steps/userMessage", {"acs_version": "0.1.0"}, "2026-01-01T00:00:00Z")
    assert entry.previous_hash is None
    assert entry.entry_hash == _recompute(entry)


def test_chain_sequence_recomputed_independently() -> None:
    """A multi-hook session's chain head sequence matches an independent walk."""
    chain = SessionChain()
    heads: list[str] = []
    prev: str | None = None
    for i in range(5):
        params = {"acs_version": "0.1.0", "request_id": f"r{i}"}
        entry = chain.append("s1", f"r{i}", "steps/toolCallRequest", params, "2026-01-01T00:00:00Z")
        # Each entry chains onto the prior head.
        assert entry.previous_hash == prev
        assert entry.entry_hash == _recompute(entry)
        prev = entry.entry_hash
        heads.append(entry.entry_hash)
    assert chain.head("s1") == heads[-1]
    assert len(set(heads)) == 5  # all distinct


def test_request_hash_is_jcs_sha256() -> None:
    """request_hash is the SHA-256 of the JCS canonicalisation of params."""
    params = {"b": 2, "a": 1}
    assert request_hash(params) == hashlib.sha256(canonicalize(params)).hexdigest()


def test_client_head_match_ok() -> None:
    """A client head matching the Guardian's current head passes."""
    chain = SessionChain()
    entry = chain.append("s1", "r1", "steps/userMessage", {}, None)
    chain.verify_client_head("s1", entry.entry_hash)  # no raise


def test_client_head_mismatch_raises() -> None:
    """A client head disagreeing with the Guardian's head is CHAIN_MISMATCH."""
    chain = SessionChain()
    chain.append("s1", "r1", "steps/userMessage", {}, None)
    with pytest.raises(AcsError) as exc:
        chain.verify_client_head("s1", "f" * 64)
    assert exc.value.code == AcsErrorCode.CHAIN_MISMATCH


def test_client_head_before_any_entry_raises() -> None:
    """A client head submitted before any entry exists is a mismatch."""
    chain = SessionChain()
    with pytest.raises(AcsError) as exc:
        chain.verify_client_head("s1", "a" * 64)
    assert exc.value.code == AcsErrorCode.CHAIN_MISMATCH
