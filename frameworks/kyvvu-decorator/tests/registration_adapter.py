"""Stub the platform answer while exercising the decorator integration registration adapter."""

from __future__ import annotations

from typing import Any, Literal
from contextlib import contextmanager
from unittest.mock import patch

from kyvvu_engine import AgentProfile, PlatformClient
from kyvvu_engine.io.platform import Registration


@contextmanager
def registration_reply(
    response: dict[str, Any], source: Literal["platform", "cache", "stale_cache"] = "platform",
) -> Any:
    """Return a patch that preserves the real registration data merge."""
    def answer(
        client: PlatformClient, profile: AgentProfile, *, risk_classification: str | None = None,
    ) -> Registration:
        return PlatformClient._registration(
            response, client._caller_fields(profile, risk_classification), source,
        )

    with patch.object(PlatformClient, "register_agent", autospec=True, side_effect=answer) as mocked:
        yield mocked
