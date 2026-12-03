# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Read the on-disk policy cache at ``~/.kyvvu/integrations/claude-code/policy_cache.json``.

Every hook invocation is a fresh process, so this file carries policy state
between them. The platform client now writes the fetch outcome and served
agent in one envelope. This reader also accepts envelopes from older releases
so a cache-only ``PreToolUse`` can distinguish a successful empty answer from
a failed or never-attempted fetch, and refuse a set served for another
agent.

Which agent the set is for
--------------------------
The envelope also records ``agent_id`` -- the platform agent the
policies were served for, from the fetch's ``X-Kyvvu-Agent-Id`` header or the
runner's :attr:`~kyvvu_engine.PolicyStatus.agent_id` -- and the ``agent_key``
they were fetched under. The cache is machine-wide and every hook evaluates
under ``cfg.agent_id``, and the engine applies an agent-specific policy only to
the agent it names; a cache served for another agent therefore enforced none of
its agent-specific policies while reporting itself as enforcing.
:func:`~kyvvu_claude.policy_state.load_from_cache` compares the two. An
envelope written before the field existed is read from the one agent its
policies name (:attr:`PolicyCacheEnvelope.served_agent_id`), the inference the
runner itself makes for a cache.
"""

from __future__ import annotations

import json
import math
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from kyvvu_claude import config as config_mod
from kyvvu_claude.secure_storage import secure_write

#: Envelope version. Bumped only if a future change stops being a superset of
#: what both legacy writers produced; readers must treat its absence as
#: "written by one of the original two writers" and infer, never fail.
ENVELOPE_VERSION = 2

CACHE_FILENAME = "policy_cache.json"


class FetchOutcome(str, Enum):
    """How the most recent policy fetch ended, as persisted in the cache.

    This is the fact ``PreToolUse`` cannot otherwise have: it runs cache-only
    by design (no HTTP on the hot path), so the outcome of the fetch that
    ``SessionStart`` performed has to reach it through the file.

    Values
    ------
    success:
        A fetch completed and the ``policies`` in this envelope are what the
        source returned. An empty list therefore means the source genuinely
        has no policies — the one case in which "nothing to enforce" is an
        answer rather than a failure.
    failed:
        A fetch was attempted and did not complete. Any ``policies`` here are
        older than the source; an empty list means nothing is enforced at all.
    unknown:
        No outcome is recorded — there is no cache file, or the file predates
        this field and carries no timestamp to infer from. Treated as a
        failure for enforcement purposes, because "we never found out" must
        never read as "the source said none".
    client_upgrade_required:
        The platform answered, refusing this client as too old to serve. A failure in every other respect -- any
        ``policies`` here are
        the last set fetched before it, and keep enforcing -- but with its own
        remedy, which is an upgrade rather than the network or the key.
    """

    success = "success"
    failed = "failed"
    unknown = "unknown"
    client_upgrade_required = "client_upgrade_required"


@dataclass(frozen=True)
class PolicyCacheEnvelope:
    """A parsed policy cache file, with the fetch outcome it records.

    Attributes:
        policies: The cached policy dicts, in the shape the API returns.
        outcome: What the last recorded fetch attempt did.
        present: Whether a cache file existed at all. A missing file and a
            file recording a failed fetch are both ``policies_unavailable``,
            but only the second one proves an attempt was made.
        fetched_at: ISO-8601 instant the policies were obtained, if known.
        attempted_at: ISO-8601 instant of the last fetch attempt, if known.
        written_at: The same instant as *fetched_at* as an epoch float — the
            field :func:`~kyvvu_engine.io.disk_cache.read_disk_cache` reads.
        etag: The ``ETag`` of the fetch that produced *policies*.
        api_url: The API the policies came from.
        agent_id: The platform ``agent_id`` the writer recorded the policies
            as served for, or ``None`` when it recorded none -- an
            envelope that predates the field, or a fetch that named no agent.
            Read :attr:`served_agent_id` rather than this to decide anything.
        agent_key: The ``agent_key`` the policies were fetched under, when
            recorded. Informational: it goes into messages, never into a
            decision.
    """

    policies: list[dict[str, Any]] = field(default_factory=list)
    outcome: FetchOutcome = FetchOutcome.unknown
    present: bool = False
    fetched_at: str | None = None
    attempted_at: str | None = None
    written_at: float | None = None
    etag: str = ""
    api_url: str = ""
    agent_id: str | None = None
    agent_key: str = ""

    @property
    def named_agent_ids(self) -> frozenset[str]:
        """Every agent the cached policies name, as the engine will compare them.

        A policy with ``agent_id`` null is workspace-wide and names no agent.
        Any other value names one, including a value that is not a string,
        which is rendered with ``repr`` so that it can never compare equal to
        a configured ``agent_id`` by accident.
        """
        return named_agent_ids(self.policies)

    @property
    def served_agent_id(self) -> str | None:
        """The platform ``agent_id`` this set was served for, as best known.

        The recorded :attr:`agent_id` when the writer recorded one; otherwise
        -- an envelope from before served-agent binding, or a fetch that named no agent -- the
        single agent its policies name, which is the inference
        :class:`~kyvvu_engine.KyvvuRunner` makes for a cache it reads. ``None``
        when the set names no agent at all (only workspace-wide policies), in
        which case every policy in it applies to any agent.
        """
        if self.agent_id is not None:
            return self.agent_id
        return served_agent_id_of(self.policies)

    @property
    def is_current(self) -> bool:
        """Whether *policies* is what the source last said it was.

        ``False`` makes the set **stale** in the engine's sense: it may still
        be enforced (that is the whole point of a cache), but it is not known
        to match its source. Only an explicitly recorded success clears it —
        an unknown outcome is not a success.
        """
        return self.outcome is FetchOutcome.success

    @property
    def answered_at(self) -> float | None:
        """When the source last actually answered, as an epoch float.

        Survives a later failed attempt: :func:`record_fetch_outcome` relabels
        the envelope without touching the instant the policies were obtained,
        so this is "when we last knew the truth" rather than "when we last
        asked". ``None`` when the envelope records no successful answer.
        """
        if self.written_at is not None:
            return self.written_at
        if self.fetched_at:
            try:
                text = self.fetched_at.replace("Z", "+00:00")
                return datetime.fromisoformat(text).timestamp()
            except (ValueError, TypeError, OverflowError, OSError):
                return None
        return None

    def answered_within(self, max_age_seconds: float) -> bool:
        """Whether the last actual answer is younger than *max_age_seconds*.

        This checks freshness for cache reuse. It does not expire the last
        good policy set: an outage retains even an empty answer as stale.

        Args:
            max_age_seconds: The freshness window, normally the runner's
                ``policy_cache_max_age_seconds``.

        Returns:
            ``True`` when a recorded answer exists and is within the window. A
            timestamp in the future counts as within it: a clock skew must not
            be read as expiry.
        """
        answered = self.answered_at
        if answered is None:
            return False
        return (time.time() - answered) <= max_age_seconds


def named_agent_ids(policies: list[dict[str, Any]]) -> frozenset[str]:
    """Return every agent *policies* name, for comparison with a configured id.

    Args:
        policies: Policy dicts in the shape the API returns.

    Returns:
        The distinct non-null ``agent_id`` values. A value that is not a
        string is rendered with ``repr``: it names *some* agent, and never one
        a configured string could match.
    """
    named: set[str] = set()
    for policy in policies:
        value = policy.get("agent_id") if isinstance(policy, dict) else None
        if value is not None:
            named.add(value if isinstance(value, str) else repr(value))
    return frozenset(named)


def served_agent_id_of(policies: list[dict[str, Any]]) -> str | None:
    """Infer the platform ``agent_id`` a policy set was served for.

    Every agent-specific policy the platform serves for an ``agent_key`` names
    the same agent, so the single distinct ``agent_id`` among them is that
    agent's -- the same inference the engine's runner makes.

    Args:
        policies: Policy dicts in the shape the API returns.

    Returns:
        The one agent the set names, or ``None`` when it names none or, which
        the platform never serves, more than one.
    """
    named = named_agent_ids(policies)
    return next(iter(named)) if len(named) == 1 else None


def _recorded_agent_id(payload: dict[str, Any], path: Path) -> str | None:
    """Read the envelope's recorded ``agent_id``, refusing a corrupt one.

    Absent and ``null`` both mean "not recorded", which the reader then infers
    from the policies. Anything else that is not a non-empty string is a
    corrupt record and raises, for the same reason a non-list ``policies``
    does: inferring over it could read a cache written for another agent as
    one written for nobody, and allow.

    Args:
        payload: The raw envelope.
        path: The cache path, for the message.

    Returns:
        The recorded id, or ``None``.

    Raises:
        ValueError: If the field holds anything but ``null`` or a non-empty
            string.
    """
    value = payload.get("agent_id")
    if value is None:
        return None
    if isinstance(value, str) and value:
        return value
    raise ValueError(
        f"policy cache at {path} has an unusable 'agent_id' field ({value!r})"
    )


#: The envelope for "there is no cache file". A distinct constant so callers
#: read the absence rather than constructing a look-alike.
MISSING = PolicyCacheEnvelope()


def cache_path(config_dir: Path | None = None) -> Path:
    """Return the policy cache path for *config_dir*.

    Args:
        config_dir: Override for the config directory.

    Returns:
        Path to ``policy_cache.json``.
    """
    return (config_dir or config_mod.CONFIG_DIR) / CACHE_FILENAME


def _now_iso() -> str:
    """Return the current UTC instant in the envelope's ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _as_timestamp(value: Any) -> float | None:
    """Coerce a cache timestamp to a float, or return ``None``.

    Every rejection path here was a fail-open. ``float(10 ** 400)`` raises
    ``OverflowError``; that exception left the cache reader, reached
    ``handle_hook``, and became an allow verdict **with valid blocking policies
    sitting in the same file**. A cache is attacker-adjacent data (any process
    running as the user can write it), so parsing it must be total: unusable
    metadata is discarded and the envelope is treated as not-current, never
    raised on.

    ``bool`` is rejected because it is an ``int`` subclass and ``True`` as a
    timestamp is corruption, not a time. Non-finite values are rejected because
    ``inf`` makes every age comparison meaningless in the permissive direction.

    Args:
        value: The raw value from the envelope.

    Returns:
        The timestamp as a float, or ``None`` when it cannot be used.
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        result = float(value)
    except (OverflowError, ValueError, TypeError):
        return None
    if not math.isfinite(result):
        return None
    return result


def _read_raw(path: Path) -> tuple[dict[str, Any] | None, bool]:
    """Read the cache file without interpreting it.

    Args:
        path: The cache file path.

    Returns:
        ``(payload, present)``. *payload* is ``None`` when the file is absent
        **or** unreadable; *present* distinguishes the two, which matters
        because an unreadable file must never be silently overwritten.
    """
    if not path.exists():
        return None, False
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, True
    if not isinstance(data, dict):
        return None, True
    return data, True


def _outcome_of(payload: dict[str, Any]) -> FetchOutcome:
    """Determine the fetch outcome recorded by *payload*.

    An explicit ``fetch_outcome`` wins. Failing that, the envelope was written
    by one of the two legacy writers, and **both of them only wrote after a
    fetch had succeeded** — the engine's ``write_disk_cache`` is called at the
    end of a successful ``fetch_policies``, and ``_refresh_policies`` wrote
    only after an HTTP 200. So a timestamp from either vocabulary is evidence
    of a success. With neither field, nothing is known.

    Args:
        payload: The raw envelope.

    Returns:
        The recorded or inferred :class:`FetchOutcome`.
    """
    if "fetch_outcome" in payload:
        raw = payload["fetch_outcome"]
        if isinstance(raw, str):
            try:
                return FetchOutcome(raw)
            except ValueError:
                return FetchOutcome.unknown
        # A present but unrecognisable value is a corrupt record, not an
        # absent one. Falling through to the legacy inference here read
        # ``"fetch_outcome": false`` as a *success*, which turned an empty
        # policy list into "the source says none" and allowed everything under
        # enforce. The inference is only ever valid for an envelope that
        # predates the field.
        return FetchOutcome.unknown
    fetched_at = payload.get("fetched_at")
    legacy_success = (
        isinstance(fetched_at, str) and bool(fetched_at.strip())
    ) or _as_timestamp(payload.get("written_at")) is not None
    return FetchOutcome.success if legacy_success else FetchOutcome.unknown


def read(config_dir: Path | None = None) -> PolicyCacheEnvelope:
    """Read and interpret the policy cache.

    A *missing* cache legitimately means "nothing has been cached yet" and
    returns :data:`MISSING`. An *unreadable or malformed* cache does not: it
    means the policies that should be enforced are unknown. Swallowing that
    into an empty list would make a corrupt file indistinguishable from a
    clean slate, so corruption raises and the caller reports it.

    Args:
        config_dir: Override for the config directory.

    Returns:
        The parsed :class:`PolicyCacheEnvelope`.

    Raises:
        ValueError: If the cache exists but cannot be read or parsed, or does
            not hold a list of policy objects.
    """
    path = cache_path(config_dir)
    payload, present = _read_raw(path)
    if payload is None:
        if not present:
            return MISSING
        raise ValueError(f"policy cache at {path} is unreadable or not a JSON object")

    policies = payload.get("policies", [])
    if not isinstance(policies, list):
        raise ValueError(f"policy cache at {path} has a non-list 'policies' field")
    # Every entry has to be a mapping: ``PolicyEngine.load_policies`` calls
    # ``p.get(...)`` on each one, so ``policies: ["hello"]`` raised out of the
    # loader. Rejecting the file here means the caller reports an unreadable
    # cache -- which is the truth -- instead of the exception becoming an
    # allow verdict two frames up.
    bad = next(
        (i for i, entry in enumerate(policies) if not isinstance(entry, dict)), None
    )
    if bad is not None:
        raise ValueError(
            f"policy cache at {path} has a non-object policy at index {bad} "
            f"({type(policies[bad]).__name__})"
        )

    fetched_at = payload.get("fetched_at")
    attempted_at = payload.get("fetch_attempted_at")
    return PolicyCacheEnvelope(
        policies=policies,
        outcome=_outcome_of(payload),
        present=True,
        fetched_at=fetched_at if isinstance(fetched_at, str) else None,
        attempted_at=attempted_at if isinstance(attempted_at, str) else None,
        written_at=_as_timestamp(payload.get("written_at")),
        etag=str(payload.get("etag", "")),
        api_url=str(payload.get("api_url", "")),
        agent_id=_recorded_agent_id(payload, path),
        agent_key=str(payload.get("agent_key") or ""),
    )


def _envelope_payload(
    policies: list[dict[str, Any]],
    *,
    outcome: FetchOutcome,
    fetched_at: str | None,
    written_at: float | None,
    attempted_at: str | None,
    etag: str,
    api_url: str,
    agent_id: str | None = None,
    agent_key: str = "",
    omit_policies: bool = False,
    log_payloads: str | None = None,
) -> dict[str, Any]:
    """Build the unified superset envelope.

    ``fetched_at`` (ISO) and ``written_at`` (epoch float) are the same instant
    in the two formats the two historical readers expect; ``policy_count`` is
    derived rather than passed so it can never disagree with ``policies``.

    Args:
        policies: The policies to persist.
        outcome: The fetch outcome to record.
        fetched_at: When the policies were obtained, ISO-8601.
        written_at: The same instant as an epoch float.
        attempted_at: When the last fetch was attempted, ISO-8601.
        etag: The ``ETag`` of the fetch that produced *policies*.
        api_url: The API the policies came from.
        agent_id: The platform agent the policies were served for, or
            ``None`` when it is not known; written either way, so a reader can
            tell "recorded as unknown" from an envelope that predates it.
        agent_key: The ``agent_key`` the policies were fetched under.
        omit_policies: Leave ``policies`` and ``written_at`` out entirely.
            Used for a failure record written where no cache existed, so the
            file says "a fetch failed" without also saying "and here is the
            policy set, which is empty". The distinction is not cosmetic:
            :func:`~kyvvu_engine.io.disk_cache.read_disk_cache` requires a
            list-valued ``policies``, and the engine's own disk-source loader
            skips its age check when ``written_at`` is ``None`` — so an
            ``{"policies": [], "written_at": null}`` failure record read to the
            *engine* as a successful "the source has no policies", the exact
            reassuring-but-wrong signal non-enforcement reporting exists to remove. Omitting both
            makes that reader see an invalid cache and report nothing loaded,
            which agrees with this package.

    Returns:
        The envelope, ready to serialise.
    """
    payload: dict[str, Any] = {
        "schema": ENVELOPE_VERSION,
        # New in non-enforcement reporting: the fetch outcome, which is the whole point of the file
        # for a cache-only reader.
        "fetch_outcome": outcome.value,
        "fetch_attempted_at": attempted_at,
        # Read by this package (legacy vocabulary).
        "fetched_at": fetched_at,
        "etag": etag,
        "api_url": api_url,
        # New in served-agent binding: which agent the policies are for. The hooks evaluate
        # under cfg.agent_id, and a set served for another agent enforces none
        # of its agent-specific policies.
        "agent_id": agent_id,
        "agent_key": agent_key,
        "log_payloads": log_payloads,
    }
    if not omit_policies:
        # Read by kyvvu_engine.io.disk_cache.read_disk_cache.
        payload["written_at"] = written_at
        payload["policy_count"] = len(policies)
        payload["policies"] = policies
    return payload


def _atomic_write(path: Path, payload: dict[str, Any]) -> None:
    """Write *payload* to *path* atomically.

    Temp file in the same directory, then rename, so a concurrent hook process
    never reads a half-written cache — the same discipline as the engine's
    writer.

    Args:
        path: Target file path.
        payload: The envelope to serialise.
    """
    secure_write(path, json.dumps(payload, indent=2, default=str))


def write(
    policies: list[dict[str, Any]],
    config_dir: Path | None = None,
    *,
    outcome: FetchOutcome = FetchOutcome.success,
    etag: str = "",
    api_url: str = "",
    agent_id: str | None = None,
    agent_key: str = "",
) -> None:
    """Persist *policies* in the unified envelope.

    Args:
        policies: The policies to cache.
        config_dir: Override for the config directory.
        outcome: The fetch outcome to record; the default is the only one that
            makes sense for a caller that has policies in hand.
        etag: The ``ETag`` of the fetch that produced *policies*.
        api_url: The API the policies came from.
        agent_id: The platform agent the policies were served for: the
            fetch's ``X-Kyvvu-Agent-Id``, else the one agent they name. ``None``
            when neither names one.
        agent_key: The ``agent_key`` they were fetched under.

    Raises:
        OSError: If the cache cannot be written. Callers on the enforcement
            path must guard this; a caller that has just fetched wants to know.
    """
    now = _now_iso()
    _atomic_write(
        cache_path(config_dir),
        _envelope_payload(
            policies,
            outcome=outcome,
            fetched_at=now,
            written_at=time.time(),
            attempted_at=now,
            etag=etag,
            api_url=api_url,
            agent_id=agent_id,
            agent_key=agent_key,
        ),
    )


def record_fetch_outcome(
    outcome: FetchOutcome,
    config_dir: Path | None = None,
    *,
    agent_id: str | None = None,
    agent_key: str | None = None,
) -> bool:
    """Record the outcome of a fetch this process just attempted.

    This is what lets the *next* process — a ``PreToolUse`` hook, which never
    talks to the API — tell "the source said there are no policies" from "the
    fetch failed and there was nothing cached". It also normalises an envelope
    written by the engine into the superset shape, so which writer produced
    the file stops mattering to any reader.

    Never raises: it runs alongside the enforcement path, where an exception
    becomes an allow verdict.

    **The return value is not decoration.** A caller that assumes this
    persisted will hand the next process an obsolete envelope and let it be
    authoritative: a previously-successful *empty* cache plus an unwritable
    config directory plus a failed fetch used to leave the old ``success``
    record in place, which the loader then read as ``none_configured`` — an
    allow, in enforce mode, because the failure could not be written down.
    Callers must treat ``False`` as "the cache no longer describes reality".

    Four deliberate refusals to write:

    - An **unreadable** file is left exactly as it is. Overwriting it would
      erase the evidence and silence the "cache is corrupt" report that
      ``SessionStart`` and ``PreToolUse`` both make.
    - A **malformed** ``policies`` or ``agent_id`` field is treated the same
      way, for the same reason.
    - A **success** with no file present writes nothing. The policies are not
      in hand here (the engine's writer owns that), so the only envelope this
      could write is an empty one — which would claim the source answered
      "none" when in truth the cache write failed. Leaving the file absent
      keeps the next process on ``policies_unavailable``, which is true.
    - A **failure** preserves any policies already cached, and only relabels
      the envelope. A failed refresh does not invalidate the last known set;
      it makes it stale. The agent the set was served for is preserved with
      it: the policies have not changed, so neither has whose they are.

    Args:
        outcome: What the fetch attempt did.
        config_dir: Override for the config directory.
        agent_id: For a success only: the platform agent the fetch served the
            policies for, normally the runner's ``policy_status().agent_id``
            straight after it. Ignored for a failure.
        agent_key: For a success only: the ``agent_key`` fetched under.

    Returns:
        ``True`` when the envelope on disk now records *outcome*. ``False``
        when it does not — nothing was written, or the write failed — which
        means no later process can learn this outcome from the file.
    """
    try:
        path = cache_path(config_dir)
        payload, present = _read_raw(path)
        if payload is None and present:
            return False  # unreadable: leave the corruption legible
        if payload is None and outcome is FetchOutcome.success:
            return False  # nothing to relabel and no policies in hand
        existing = payload or {}
        policies = existing.get("policies", [])
        if not isinstance(policies, list):
            return False  # malformed: same reasoning as unreadable
        stored_agent = existing.get("agent_id")
        if stored_agent is not None and not (isinstance(stored_agent, str) and stored_agent):
            return False  # malformed agent record: keep the corruption legible
        now = _now_iso()
        recorded_agent = existing.get("agent_id")
        recorded_key = existing.get("agent_key")
        if outcome is FetchOutcome.success:
            fetched_at: str | None = now
            written_at: float | None = time.time()
            # The engine has just rewritten the file with what the fetch
            # returned, so the agent is the fetch's, not the old envelope's.
            recorded_agent = agent_id
            recorded_key = agent_key if agent_key is not None else recorded_key
        else:
            # A failed attempt does not change WHEN the cached set was
            # obtained, so those two fields keep whatever the successful fetch
            # that produced the policies left behind. That instant is what
            # gives an empty answer its blip tolerance -- see
            # PolicyCacheEnvelope.answered_within.
            raw_fetched = existing.get("fetched_at")
            fetched_at = raw_fetched if isinstance(raw_fetched, str) else None
            written_at = _as_timestamp(existing.get("written_at"))
        _atomic_write(
            path,
            _envelope_payload(
                policies,
                outcome=outcome,
                fetched_at=fetched_at,
                written_at=written_at,
                attempted_at=now,
                etag=str(existing.get("etag", "")),
                api_url=str(existing.get("api_url", "")),
                agent_id=recorded_agent if isinstance(recorded_agent, str) else None,
                agent_key=str(recorded_key or ""),
                # No prior cache: record only that a fetch failed, without a
                # policy set the engine's reader would take as an answer.
                omit_policies=not present,
                log_payloads=(
                    existing.get("log_payloads") if existing.get("log_payloads") in ("full", "metadata_only") else None
                ),
            ),
        )
        return True
    except Exception:  # noqa: BLE001 — telemetry must never break enforcement
        return False
