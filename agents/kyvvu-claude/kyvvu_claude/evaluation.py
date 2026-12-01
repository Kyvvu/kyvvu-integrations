"""The engine boundary for the Claude Code integration.

Everything that constructs a :class:`~kyvvu_engine.io.runner.KyvvuRunner` or
calls its ``evaluate`` / ``record`` / ``restore_*`` methods lives here, so the
hook path and the history report share one way of turning a mapped tool call
into a decision and cannot drift apart.

The module owns three things:

- building and populating a runner (:func:`build_runner`, :func:`load_runner_policies`);
- running a mapped :class:`~kyvvu_engine.schemas.Behavior` through that runner
  and classifying the result into the decision Claude Code is shown
  (:func:`evaluate_tool_call`, :func:`classify_pretool_result`);
- feeding prior steps back into a runner so path and taint rules see them
  (:func:`record_behavior`, :func:`restore_intent`, :func:`restore_task`).

The agent decision table (:func:`classify_pretool_result`) is defined
once here. The live ``PreToolUse`` hook and ``kyvvu-claude report`` both read
it, so a replay and a live session reach the identical verdict for the
identical result.
"""

from __future__ import annotations

import hashlib
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kyvvu_engine import KyvvuClientUpgradeRequired, PolicyLoadState, PolicySourceKind

from kyvvu_claude import config as config_mod
from kyvvu_claude import policy_cache
from kyvvu_claude.policy_cache import FetchOutcome
from kyvvu_claude.secure_storage import secure_dir

if TYPE_CHECKING:  # pragma: no cover - typing only
    from kyvvu_claude.policy_state import LoadOutcome


# Cache files are replaced atomically. Keep one diagnosis per resident runner,
# path, agent and trust mode, and trust it only for the exact current file
# identity. A miss takes the full existing reader and loader path.
_PolicyRevision = tuple[int, int, int, int]
_PolicyCacheKey = tuple[int, str, str | None, bool]


@dataclass(frozen=True)
class _PolicyCacheEntry:
    revision: _PolicyRevision
    envelope: policy_cache.PolicyCacheEnvelope
    diagnosis: LoadOutcome


_POLICY_CACHE: dict[_PolicyCacheKey, _PolicyCacheEntry] = {}
_POLICY_CACHE_LOCK = threading.Lock()
_POLICY_CACHE_LIMIT = 64


def _policy_cache_revision(config_dir: Path | None) -> _PolicyRevision | None:
    """Return the complete local identity of an atomically replaced cache file."""
    try:
        stat = policy_cache.cache_path(config_dir).stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _policy_cache_path(config_dir: Path | None) -> str:
    return str(policy_cache.cache_path(config_dir).resolve())


def clear_policy_cache() -> None:
    """Release this process's per-source policy answers (a test does this)."""
    with _POLICY_CACHE_LOCK:
        _POLICY_CACHE.clear()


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


def build_runner(
    config: config_mod.Config,
    config_dir: Path | None = None,
    *,
    session_id: str | None = None,
) -> Any:
    """Build a :class:`~kyvvu_engine.io.runner.KyvvuRunner` for one hook call.

    The runner owns policy fetch, disk caching, and evaluation. Each hook
    invocation is a fresh, short-lived process, so the background sweeper is
    disabled — any background thread would just leak because the process exits
    before the interval fires. The policy TTL and the cache max age are both
    :data:`POLICY_TTL_SECONDS`, and a hook that knows its session reports
    :func:`session_instance_id` as its instance, so the platform meters a
    session's fetches as one window. Trace logging is handled separately, so
    ``log_location="none"`` keeps the runner from building its own trace
    exporters.

    Incidents are different: the runner owns them, so the incident sink is
    configured here (``incident_location`` / ``incident_format``, inheriting
    the trace sink by default). The engine reports incidents from
    ``evaluate()`` through that sink — nothing incident-specific lives in the
    hook.

    With ``incident_format=otlp`` the runner builds a ``TracerProvider`` whose
    spans are batched. A hook never calls ``runner.stop()`` (it is a short-lived
    per-event subprocess), so the span flush relies on OpenTelemetry's
    ``shutdown_on_exit=True`` ``atexit`` handler.

    Args:
        config: Current configuration.
        config_dir: Override for the config directory.
        session_id: The hook event's Claude Code session id, or ``None`` when
            the event carried none; a session-less hook gets a random instance.

    Returns:
        A configured ``KyvvuRunner`` instance.
    """
    from kyvvu_engine import KyvvuRunner, PlatformClient

    from kyvvu_claude import __version__
    from kyvvu_engine import register_client

    register_client("kyvvu-claude", __version__)
    settings = _runner_settings(config, config_dir)
    # ``sweep_enabled`` is a runner keyword rather than a settings field so
    # that the runner records it as an explicit choice and does not warn that
    # task memory is unbounded: a hook is one process per call, and exits
    # long before that matters (#798).
    #
    # A hook that knows its session names a stable metering instance derived
    # from it, so one session's fetches count as one window; a session-less
    # hook, or one not sourcing from the platform, leaves the runner to use its
    # own default instance (a3412579).
    platform = (
        PlatformClient(settings, instance_id=session_instance_id(session_id))
        if session_id is not None and settings.policy_source_kind() is PolicySourceKind.api
        else None
    )
    return KyvvuRunner(settings=settings, platform=platform, sweep_enabled=False)


def _runner_settings(config: config_mod.Config, config_dir: Path | None) -> Any:
    """The ``KyvvuSettings`` every runner of *config* is built from (:func:`build_runner`)."""
    from kyvvu_engine import KyvvuSettings

    cache_path = policy_cache.cache_path(config_dir)
    secure_dir(cache_path.parent)
    return KyvvuSettings(
        api_url=config.api_url,
        api_key=config.api_key or None,
        agent_key=config.agent_key,
        # ``--local`` mode: an unregistered agent (no ``api_key``) with a
        # bundled manifest named here loads from it, with no network. The
        # engine's own source precedence then means a registered agent -- one
        # with ``api_key`` and ``agent_key`` -- fetches from the platform and
        # this file is ignored, so switching to the platform needs no special
        # case here. Empty leaves the platform as the only source.
        policy_file=config.effective_policy_file,
        policy_ttl_seconds=POLICY_TTL_SECONDS,
        policy_cache_max_age_seconds=POLICY_TTL_SECONDS,
        policy_cache_path=str(cache_path),  # CONFIG_DIR / policy_cache.json
        fail_mode=config.fail_mode,
        log_location="none",  # trace flushing is handled outside the runner
        incident_location=config.effective_incident_location,  # runner owns incidents
        incident_format=config.effective_incident_format,
    )


def local_policies(policy_file: str | Path) -> list[dict[str, Any]]:
    """The policies of the manifest(s) *policy_file* names, shaped as the cache holds them.

    ``--local`` has no account, so the manifest is the policy source: setup
    seeds the cache from it, and the runner loads it again when it starts and
    at every refresh (:func:`refresh_policies`).

    Args:
        policy_file: A manifest path, or a comma-separated list of them.

    Returns:
        The policies, with ``id`` and ``enabled`` filled in.

    Raises:
        ManifestError: A manifest cannot be read or is invalid.
        PolicyLoadError: A policy does not match its rule.
    """
    from kyvvu_engine import load_manifest_policies

    return [
        {**policy, "id": index, "enabled": True}
        for index, policy in enumerate(load_manifest_policies(policy_file), start=1)
    ]


def refresh_policies(
    config: config_mod.Config,
    config_dir: Path | None = None,
    *,
    session_id: str | None = None,
) -> None:
    """Bring the on-disk policy set up to date with *config*'s policy source.

    What the per-session serve runs when a session starts, so that no hook
    waits on it; the hooks go on reading the cache this writes.

    - **The platform** (a registered install) is asked only on behalf of a
      session, and the fetch is metered as that session's instance
      (:func:`session_instance_id`): the fetch ``SessionStart`` makes inline
      in a process per hook. The client records the outcome in the cache
      envelope, so a failed fetch leaves the last set enforcing, marked stale.
      With no session there is no fetch.
    - **A local manifest** (``--local``) is read again, with no network. One
      that cannot be loaded is recorded as a failed fetch, which keeps the
      last set enforcing, marked stale.

    Args:
        config: The configuration in effect.
        config_dir: Override for the config directory.
        session_id: The session a platform fetch is made for and metered as.

    Raises:
        OSError: The policies read from a local manifest cannot be cached.
    """
    source = _runner_settings(config, config_dir).policy_source_kind()
    if source is PolicySourceKind.local:
        try:
            policies = local_policies(config.effective_policy_file)
        except Exception as exc:  # noqa: BLE001 - the last set keeps enforcing, marked stale
            print(f"[kyvvu] Could not load {config.effective_policy_file}: {exc}", file=sys.stderr)
            policy_cache.record_fetch_outcome(FetchOutcome.failed, config_dir)
            return
        policy_cache.write(policies, config_dir)
    elif source is PolicySourceKind.api and session_id is not None:
        try:
            build_runner(config, config_dir, session_id=session_id).fetch_policies()
        except Exception as exc:  # noqa: BLE001 - recorded in the cache by the client
            print(f"[kyvvu] Policy refresh failed: {exc}", file=sys.stderr)


def _cache_revision(config_dir: Path | None = None) -> tuple[int, int] | None:
    """Identify the cache file replaced by the client's atomic write."""
    try:
        stat = policy_cache.cache_path(config_dir).stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


def load_runner_policies(
    runner: Any,
    config_dir: Path | None = None,
    *,
    agent_id: str | None,
    fetch_from_api: bool = True,
    trusted: bool = True,
) -> LoadOutcome:
    """Load policies into the runner and report what that produced.

    Returns a :class:`~kyvvu_claude.policy_state.LoadOutcome` rather than a count,
    because a count cannot tell an unassigned agent from a failed fetch from a
    fully rejected policy set — see :mod:`kyvvu_claude.policy_state` (#414).

    When *fetch_from_api* is ``True`` (used by ``SessionStart``), attempts a
    live API fetch, which also refreshes the on-disk cache, and **records the
    outcome in the cache envelope** so the cache-only ``PreToolUse`` processes
    that follow can tell "the source has no policies" from "the fetch failed".
    On a failed fetch it falls back to whatever the cache holds, marked stale.
    A successful fetch also records **which agent** the platform served the
    set for (#853), and is reported unavailable when that is not *agent_id*:
    the runner would refuse every evaluation under it, and the cache-only
    hooks that follow must refuse it too.

    When *fetch_from_api* is ``False`` (used by ``PreToolUse``), loads directly
    from the disk cache — no HTTP call on the hot path.

    Note that a failed fetch is *not* an exception:
    :meth:`KyvvuRunner.fetch_policies` logs a network failure and returns, so
    the authoritative signal is ``policy_status().last_fetch_succeeded``, not
    the absence of a raise. Only a configuration error (no ``api_key``, no
    ``agent_key``) actually raises.

    The disk-cache fallback is gated on the fetch having failed, not on the
    policy count being zero. A *successful* fetch that returns an empty set is
    the source saying "nothing is assigned", and quietly re-enforcing a stale
    cache over that answer would both mask the real state and enforce policies
    that have since been deleted.

    Args:
        runner: The ``KyvvuRunner`` to populate.
        config_dir: Override for the config directory.
        agent_id: The ``agent_id`` the config names, which this process will
            evaluate under. Required: see
            :func:`~kyvvu_claude.policy_state.load_from_cache`.
        fetch_from_api: Whether to attempt a live API fetch.
        trusted: ``False`` when a previous step in this session already found
            that the cache may not describe reality, so an envelope claiming
            an empty source must not be believed. Carried in session state, so
            a ``PreToolUse`` process inherits what ``SessionStart`` learned.

    Returns:
        The resulting :class:`~kyvvu_claude.policy_state.LoadOutcome`.

    Raises:
        ValueError: If the cache file exists but cannot be read or parsed. The
            caller must convert this into an ``unavailable`` outcome rather
            than let it reach ``handle_hook`` — see
            :func:`~kyvvu_claude.session_handlers._policy_outcome`.
    """
    from kyvvu_claude import policy_state

    if runner.settings.policy_source_kind() is PolicySourceKind.local:
        return policy_state.enforcing(runner.ensure_policies())

    fetch_revision = _cache_revision(config_dir) if fetch_from_api else None
    persisted = True
    if fetch_from_api:
        fetch_raised = False
        refused_as_too_old = False
        try:
            persisted = runner.fetch_policies() is True
        except KyvvuClientUpgradeRequired:
            # Not absorbed here (#791): the cache records it, and
            # load_from_cache below decides -- the cached set keeps enforcing
            # (stale_cache), and with none the session is unavailable and
            # denies under enforce. Nor printed here (#820): the exception was
            # raised before the cache was consulted, so it can only say
            # "nothing can be enforced", which a held cache then contradicts.
            # The runner announces the one upgrade line, naming what is really
            # held, when load_from_cache loads the set.
            fetch_raised = True
            refused_as_too_old = True
        except Exception as exc:
            fetch_raised = True
            print(f"[kyvvu] Policy fetch error: {exc}", file=sys.stderr)

        succeeded = not fetch_raised and bool(runner.policy_status().last_fetch_succeeded)
        if succeeded:
            served = runner.policy_status().agent_id
            mismatch = policy_state.agent_mismatch(
                agent_id,
                (served,),
                agent_key=runner.settings.agent_key or "",
                source=PolicySourceKind.api,
            )
            if mismatch is not None:
                return mismatch
            return policy_state.enforcing(
                runner.policy_status(),
                cause=(None if persisted else policy_state.UnavailableCause.cache_not_persisted),
                detail=None if persisted else str(policy_cache.cache_path(config_dir)),
            )
    if fetch_from_api:
        # Preserve the fetch failure / persistence diagnosis exactly. The
        # resident shortcut below is only for the cache-only hot path.
        envelope = policy_cache.read(config_dir)
        if not succeeded:
            expected = FetchOutcome.client_upgrade_required if refused_as_too_old else FetchOutcome.failed
            persisted = _cache_revision(config_dir) != fetch_revision and envelope.outcome is expected
            if not persisted:
                trusted = False
        return policy_state.load_from_cache(
            runner,
            envelope,
            agent_id=agent_id,
            max_age_seconds=float(runner.settings.policy_cache_max_age_seconds),
            trusted=trusted,
            detail=None
            if trusted
            else (f"the fetch outcome could not be written to {policy_cache.cache_path(config_dir)}"),
        )

    cache_key = (id(runner), _policy_cache_path(config_dir), agent_id, trusted)
    for _attempt in range(3):
        revision = _policy_cache_revision(config_dir)
        with _POLICY_CACHE_LOCK:
            cached = _POLICY_CACHE.get(cache_key)
        if cached is not None and cached.revision == revision and revision is not None:
            # Reuse a recent diagnosis without reading the envelope again.
            # Older snapshots are reloaded; their last good set remains usable.
            if cached.envelope.is_current or cached.envelope.answered_within(
                float(runner.settings.policy_cache_max_age_seconds)
            ):
                status = runner.policy_status()
                if status.source == PolicySourceKind.disk_cache.value and (
                    status.load_state
                    in (
                        PolicyLoadState.enforcing,
                        PolicyLoadState.stale_cache,
                        PolicyLoadState.none_configured,
                    )
                ):
                    if _policy_cache_revision(config_dir) == revision:
                        # Preserve the boundary's original diagnosis.
                        return cached.diagnosis
                    continue

        # Read and load one stable snapshot. If an atomic replacement wins the
        # race, retry rather than accepting the old identity for new contents.
        envelope = policy_cache.read(config_dir)
        if _policy_cache_revision(config_dir) != revision:
            continue
        outcome = policy_state.load_from_cache(
            runner,
            envelope,
            agent_id=agent_id,
            max_age_seconds=float(runner.settings.policy_cache_max_age_seconds),
            trusted=trusted,
        )
        if _policy_cache_revision(config_dir) != revision:
            continue
        if revision is not None and outcome.governed:
            with _POLICY_CACHE_LOCK:
                while len(_POLICY_CACHE) >= _POLICY_CACHE_LIMIT:
                    _POLICY_CACHE.pop(next(iter(_POLICY_CACHE)))
                _POLICY_CACHE[cache_key] = _PolicyCacheEntry(
                    revision,
                    envelope,
                    outcome,
                )
        return outcome
    raise ValueError("policy cache changed repeatedly while it was being read")


# Severity order for choosing which failed policy sets the decision and names
# the reason. The engine's aggregator takes the maximum, so the reason must
# name the same policy — not the first in evaluation order. Unknown severities
# sort below ``low``.
_SEVERITY_ORDER: dict[str, int] = {"low": 0, "medium": 1, "high": 2, "critical": 3}


def _severity_rank(severity: str) -> int:
    """Rank a severity for selecting the worst failed policy (unknown = -1)."""
    return _SEVERITY_ORDER.get(severity, -1)


def _worst_violated(violated: list[Any]) -> Any | None:
    """Return the highest-severity failed policy, ties broken by position.

    ``violated`` is already in evaluation order, so the first failure on a tie
    is kept. Returns ``None`` for an empty list.
    """
    if not violated:
        return None
    best = violated[0]
    best_rank = _severity_rank(best.severity)
    for policy in violated[1:]:
        rank = _severity_rank(policy.severity)
        if rank > best_rank:
            best, best_rank = policy, rank
    return best


@dataclass(frozen=True)
class PreToolVerdict:
    """The decision a ``PreToolUse`` evaluation yields, and what named it.

    One place computes the Claude Code decision, so the live
    hook and ``kyvvu-claude report`` cannot disagree about what a step would do:
    they both read this. ``decision`` is what Claude Code is told — ``"deny"``,
    ``"ask"`` or ``"allow"`` — and ``policy_name`` / ``severity`` name the
    failed policy that set it (the highest-severity failure, ties broken by
    evaluation order), or ``None`` for a clean allow.

    Attributes:
        decision: ``"deny"``, ``"ask"`` or ``"allow"``.
        policy_name: The policy that set the decision, or ``None`` on a clean
            allow.
        severity: That policy's severity, or ``None`` on a clean allow.
    """

    decision: str
    policy_name: str | None
    severity: str | None


def classify_pretool_result(result: Any, *, enforce: bool) -> PreToolVerdict:
    """Render the shared agent decision rule in Claude's permission protocol.

    Claude cannot display a warning while continuing, so every warning asks.
    Monitor mode continues without enforcing the returned decision. The worst
    violated policy supplies the message, independently of the shared rule.
    """
    from kyvvu_engine import agent_decision

    decision = agent_decision(result.action, result.policies, can_show_warning=False)
    if decision == "allow":
        return PreToolVerdict("allow", None, None)
    worst = _worst_violated([p for p in result.policies if p.violated])
    return PreToolVerdict(
        decision if enforce else "allow",
        worst.name if worst else "unknown",
        worst.severity if worst else "unknown",
    )


def evaluate_tool_call(runner: Any, behavior: Any, context: Any, *, enforce: bool) -> tuple[Any, PreToolVerdict]:
    """Evaluate one mapped tool call and classify the result.

    The one step the live ``PreToolUse`` hook and ``kyvvu-claude report`` share:
    run *behavior* through *runner* and turn the engine's result into the
    verdict Claude Code is shown. The runner raises
    :class:`~kyvvu_engine.KyvvuBlockedError` on a block decision in both enforce
    and monitor mode; that is caught here and its attached result reused, so the
    caller sees a result either way.

    Other engine exceptions (an agent-binding refusal, a task-state error) are
    left to propagate: each caller turns them into its own verdict.

    Args:
        runner: A ``KyvvuRunner`` with policies loaded and the task open.
        behavior: The mapped tool-call :class:`~kyvvu_engine.schemas.Behavior`.
        context: The :class:`~kyvvu_engine.schemas.EvalContext` to evaluate in.
        enforce: Whether this configuration blocks violations.

    Returns:
        ``(result, verdict)`` — the engine ``EvalResult`` and its
        :class:`PreToolVerdict`.
    """
    from kyvvu_engine import KyvvuBlockedError

    try:
        result = runner.evaluate(behavior, context)
    except KyvvuBlockedError as exc:
        result = exc.result
    return result, classify_pretool_result(result, enforce=enforce)


def evaluate_task_boundary(runner: Any, behavior: Any, context: Any) -> str | None:
    """Evaluate a task-boundary step and report a block reason, if any.

    A task boundary carries no verdict for Claude Code — it is evaluated so its
    start policy can refuse the task. The runner raises
    :class:`~kyvvu_engine.KyvvuBlockedError` on a block; its message is returned
    so the caller can record and surface it. An agent-binding refusal is left to
    propagate: the caller handles it separately.

    Args:
        runner: A ``KyvvuRunner`` with policies loaded.
        behavior: The task-boundary :class:`~kyvvu_engine.schemas.Behavior`.
        context: The :class:`~kyvvu_engine.schemas.EvalContext` to evaluate in.

    Returns:
        The block reason, or ``None`` when the boundary was not blocked.
    """
    from kyvvu_engine import KyvvuBlockedError

    try:
        runner.evaluate(behavior, context)
    except KyvvuBlockedError as exc:
        return str(exc)
    return None


def record_behavior(runner: Any, behavior: Any, context: Any | None = None) -> None:
    """Record a completed step in the runner so later steps see it.

    Args:
        runner: The ``KyvvuRunner`` holding the open task.
        behavior: The completed :class:`~kyvvu_engine.schemas.Behavior`.
        context: An optional :class:`~kyvvu_engine.schemas.EvalContext`.
    """
    if context is None:
        runner.record(behavior)
    else:
        runner.record(behavior, context)


def restore_intent(runner: Any, behavior: Any) -> None:
    """Restore a still-open intent into the runner's task history.

    Args:
        runner: The ``KyvvuRunner`` holding the open task.
        behavior: The open-intent :class:`~kyvvu_engine.schemas.Behavior`.
    """
    runner.restore_intent(behavior)


def restore_task(runner: Any, task_id: str, agent_id: str) -> None:
    """Reopen a task in the runner without replaying its ``task.start``.

    Used when the bounded session history has trimmed the ``task.start`` the
    runner needs before it will take any further step.

    Args:
        runner: The ``KyvvuRunner`` to reopen the task in.
        task_id: The task to reopen.
        agent_id: The agent the task belongs to.
    """
    runner.restore_task(task_id, agent_id)


def _first_sentence(text: str) -> str:
    """Return the first sentence of *text*, collapsed to a single line.

    Used for the ``ask`` reason, which reads
    ``[kyvvu] <policy name>: <description first sentence>``. Splits on the
    first period that ends a sentence; falls back to the first non-empty line.
    """
    collapsed = " ".join(text.split())
    if not collapsed:
        return ""
    head, _, _ = collapsed.partition(". ")
    head = head.rstrip(".")
    return head


def _policy_descriptions(config_dir: Path | None) -> dict[str, str]:
    """Map policy name -> description from the active (cached) policy set.

    The ``PolicyResult`` the engine returns carries no description, and the set
    a ``PreToolUse`` process enforces is loaded from the on-disk cache, so the
    cache is the authoritative source for the ``ask`` reason text. Any read
    failure yields an empty map; the reason then omits the description.
    """
    try:
        return {
            str(p.get("name", "")): str(p.get("description", ""))
            for p in policy_cache.read(config_dir).policies
            if isinstance(p, dict) and p.get("name")
        }
    except Exception:  # noqa: BLE001 — a missing description must never wedge the hook
        return {}
