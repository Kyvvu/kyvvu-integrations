"""Pure session launch settings shared by the hook and engine process."""

import hashlib

POLICY_TTL_SECONDS = 3600
"""How long a hook honours a fetched policy answer, and the ``policy_ttl`` it reports.

``SessionStart`` fetches and every hook reads the disk cache. The platform
meters each instance's fetch as a window this long (capped at one hour), so
the value it is told is the normal freshness window:
``policy_cache_max_age_seconds`` is set to the same number. During outages,
the last good answer remains available as ``stale_cache``.
"""


def session_instance_id(session_id: str) -> str:
    """The platform instance id for every hook of one Claude Code session.

    Each hook is its own process, so a random per-process id would bill every
    fetching hook its own metering window. Deriving it from the session id
    gives one session's hooks one window and different sessions different ones.
    It is a digest rather than the id itself, so usage records do not name a
    local transcript, and it always fits the platform's identifier grammar.

    Args:
        session_id: The Claude Code session id, already validated by the hook
            dispatcher.

    Returns:
        A stable ``claude-code:<hex>`` instance identifier.
    """
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:32]
    return f"claude-code:{digest}"

