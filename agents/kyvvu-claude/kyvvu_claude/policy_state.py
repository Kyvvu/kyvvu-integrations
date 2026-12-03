# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Is this Claude Code session governed, and if not, why not?

A policy *count* answers neither question. ``0`` means "the org has no
policies" and "the fetch failed", situations that need different fixes and
used to produce one identical silent allow. A third, a cached set containing a
policy the engine cannot load, raises ``PolicyLoadError`` rather than
loading in part; :func:`load_from_cache` turns that into an unavailable outcome
(:attr:`UnavailableCause.unloadable_set`) so that it denies under ``enforce``
instead of reaching the hook handler's catch-all and becoming an allow.

The distinction itself is not redefined here. :class:`PolicyLoadState` is the
engine's primitive and this module is a **mapping over it**, onto the
three session states:

===========================  ===========================  ====================
:class:`PolicyLoadState`     Session state                 Under ``enforce``
===========================  ===========================  ====================
``enforcing``                ``policies_loaded``           evaluate
``stale_cache``              ``policies_loaded``           evaluate
``none_configured``          ``no_policies_configured``    allow
``unavailable``              ``policies_unavailable``      **deny**
===========================  ===========================  ====================

Two rows carry the judgement:

``stale_cache`` is **governed.** It is reachable on *any* failed
refresh over a live set, not only a cold start — so it is the ordinary shape of
a laptop that lost its network mid-session. Policies are being enforced; they
are merely older than the source's current set. Treating that as unavailable
would deny every tool call on a transient API blip, which is a worse failure
than enforcing a five-minute-old policy set.

A cached set the engine refuses to load is **unavailable.** Nothing is being
enforced, so for the enforce decision it has to behave exactly like an
unreachable source. Its *message* must not, though: an unreachable source is
fixed by restoring the network or the credentials, a refused set by fixing the
policy definitions. Same verdict, different remedy — which is what
:class:`UnavailableCause` exists to keep straight.

``no_policies_configured`` stays an **allow even under ``enforce``**, because
the alternative makes a legitimately empty organisation unusable — every tool
call denied on a correctly configured account with nothing assigned yet.

A cached set **served for another agent** than the one this kyvvu-claude
config names is **unavailable** too, with
:attr:`UnavailableCause.agent_mismatch`. The engine applies an agent-specific
policy only to the agent it names, so evaluating that set under the configured
id would enforce none of them
-- while reporting ``enforcing``. A config that names no agent at all is the
same case: nothing is evaluated under an empty id.

A **blocked registration** (``PolicyStatus.registration_blocked``, registration enforcement) is
treated as unavailable whatever the load state: the agent's registration
violates a blocking policy, so no tool call may be checked as if it were
permitted to run at all. It denies under ``enforce``, with its own cause
(:attr:`UnavailableCause.registration_blocked`) and its own remedy.

Why the verdict and the diagnosis are carried separately
--------------------------------------------------------
:class:`PolicyLoadState` says *what* is being enforced; it cannot say why not,
and a message that guesses is worse than one that says less. The first round of
this change asserted "the last policy fetch did not succeed" in every
``unavailable`` message — including the case where a fetch had succeeded and
only the *cache write* failed, where it was simply false. So
:class:`LoadOutcome` pairs the engine's status with a :class:`UnavailableCause`
established by whoever performed the load, and every message is built from the
pair.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
import os
import sys
from typing import Any

from kyvvu_engine import PolicyLoadError
from kyvvu_engine import PolicyLoadState, PolicySourceKind, PolicyStatus, StaleCause

from kyvvu_claude.policy_cache import FetchOutcome, PolicyCacheEnvelope, named_agent_ids

#: Policies are being enforced. Includes ``stale_cache``: the set may be older
#: than its source, but it IS being applied to every tool call.
POLICIES_LOADED: frozenset[PolicyLoadState] = frozenset({
    PolicyLoadState.enforcing,
    PolicyLoadState.stale_cache,
})

#: The source answered, and its answer was "no policies". Nothing is enforced
#: and nothing is wrong.
NO_POLICIES_CONFIGURED: frozenset[PolicyLoadState] = frozenset({
    PolicyLoadState.none_configured,
})

#: Nothing is enforced and something IS wrong: the source did not answer.
POLICIES_UNAVAILABLE: frozenset[PolicyLoadState] = frozenset({
    PolicyLoadState.unavailable,
})

#: Every engine state, mapped to the non-enforcement reporting name for it. Exhaustive by
#: construction, and ``tests/test_policy_state.py`` fails if a new
#: :class:`PolicyLoadState` member is added without being classified here —
#: which is the whole reason this is a mapping and not a parallel enum.
STATE_LABELS: dict[PolicyLoadState, str] = {
    **dict.fromkeys(POLICIES_LOADED, "policies_loaded"),
    **dict.fromkeys(NO_POLICIES_CONFIGURED, "no_policies_configured"),
    **dict.fromkeys(POLICIES_UNAVAILABLE, "policies_unavailable"),
}


def upgrade_remedy() -> str:
    """Upgrade the owning uv tool when known, otherwise name both installers."""
    prefix = Path(sys.prefix).resolve()
    uv_dir = os.environ.get("UV_TOOL_DIR")
    is_tool = prefix.parent.name == "tools" or (uv_dir is not None and prefix.parent == Path(uv_dir).resolve())
    if is_tool and prefix.name == "kyvvu-cli":
        return "Install with 'uv tool install kyvvu-claude', then run 'kyvvu-claude setup --repair'."
    command = "'uv tool upgrade kyvvu-claude'"
    if not (is_tool and prefix.name == "kyvvu-claude"):
        command += " (uv tool install) or 'pip install -U kyvvu-claude' (pip/project install)"
    return f"Upgrade with {command}, then run 'kyvvu-claude refresh'."


class UnavailableCause(str, Enum):
    """Why a load ended somewhere other than plainly enforcing.

    The verdict comes from :class:`PolicyLoadState`; this is the *diagnosis*,
    and it exists because the two are established in different places. The
    engine knows what it was handed. Only the caller that performed the load
    knows whether the source answered, whether the file it read was parseable,
    and whether what it learned could be written down.

    Values
    ------
    recorded_fetch_failure:
        The cache records a fetch that did not succeed. This is the only cause
        entitled to talk about the network and the credentials.
    no_usable_cache:
        No cache file, or one that records no successful answer. A cache-only
        process cannot ask the source, so it cannot say more than this — an
        unwritable config directory is as likely as an absent one.
    unreadable_cache:
        A cache file exists and could not be parsed. Distinct from absence
        because it is the state a *deliberately* corrupted cache produces, and
        because it is repaired differently (delete the file, re-fetch).
    cache_not_persisted:
        A fetch succeeded and the result could **not** be written to the cache.
        The session that fetched is governed; every cache-only hook process
        after it is not. Nothing about the fetch failed, so no message about
        this may say that one did.
    unloadable_set:
        The cache holds a policy set the engine refuses to load (an unknown
        ``rule_type``, params that do not match the rule, a duplicate name):
        ``load_policies`` raised ``PolicyLoadError``, nothing was loaded, and
        the error names each policy.
    undeterminable:
        The policy state could not be established at all — an unforeseen
        exception while loading. Reported as unavailable, because an
        unrecognised failure is not evidence of enforcement.
    registration_blocked:
        The policies loaded, but the agent's registration violates a blocking
        ``agent_registration`` policy, so the runner refuses every
        step. Treated as unavailable whatever the load state, which denies
        under ``enforce``; fixed by changing the registration or the policy,
        not the cache or the network.
    client_upgrade_required:
        The platform refused this kyvvu-claude as too old to serve and
        no cached set is available. Unavailable, so it denies under
        ``enforce`` exactly as an unreachable source does; fixed by upgrading
        kyvvu-claude, not by the network or the key. With a cached set the
        session stays governed (``stale_cache``) and is only warned.
    agent_mismatch:
        The policy set was served for another agent than the one this
        kyvvu-claude config names, or the config names no agent at all: the agent was re-created on the platform,
        ``init``
        re-registered to another agent and its refresh failed, or the config
        was edited or copied by hand. None of the served agent's own policies
        would apply, so nothing is evaluated; it denies under ``enforce``
        exactly as an unloadable set does. Fixed by ``kyvvu-claude setup``,
        which registers this machine again and fetches its policies.
    """

    recorded_fetch_failure = "recorded_fetch_failure"
    no_usable_cache = "no_usable_cache"
    unreadable_cache = "unreadable_cache"
    cache_not_persisted = "cache_not_persisted"
    unloadable_set = "unloadable_set"
    undeterminable = "undeterminable"
    registration_blocked = "registration_blocked"
    client_upgrade_required = "client_upgrade_required"
    agent_mismatch = "agent_mismatch"


@dataclass(frozen=True)
class LoadOutcome:
    """The engine's policy status plus the diagnosis that goes with it.

    Attributes:
        status: The runner's :class:`~kyvvu_engine.schemas.PolicyStatus`; the
            authority on *what* is being enforced.
        cause: Why, when this is not a plainly enforcing load. ``None`` for a
            clean enforcing load and for an ordinary ``none_configured``.
        detail: The concrete thing to name — a cache path, an exception. Goes
            into the operator-facing message; never into a decision.
        stale_answer: The recorded answer is older than its source but still
            within ``policy_cache_max_age_seconds``, so it is being honoured.
            Set for a tolerated *empty* answer, which the engine would
            otherwise have to report as ``unavailable``.
    """

    status: PolicyStatus
    cause: UnavailableCause | None = None
    detail: str | None = None
    stale_answer: bool = False

    @property
    def state(self) -> PolicyLoadState:
        """The engine's load state for this outcome."""
        return self.status.load_state

    @property
    def registration_blocked(self) -> bool:
        """Whether the agent's registration is blocked by a policy."""
        return bool(self.status.registration_blocked)

    @property
    def governed(self) -> bool:
        """Whether tool calls in this outcome are checked against policy.

        ``False`` while the registration is blocked: no tool call may run, so
        none is checked as if it might.
        """
        return is_governed(self.state) and not self.registration_blocked

    @property
    def unavailable(self) -> bool:
        """Whether no tool call may be checked *and* that is a fault to be fixed.

        Includes a blocked registration, so it denies under ``enforce``
        exactly as an unavailable policy set does.
        """
        return is_unavailable(self.state) or self.registration_blocked


def label(state: PolicyLoadState) -> str:
    """Return non-enforcement reporting's name for *state*.

    Args:
        state: The engine's load state.

    Returns:
        ``"policies_loaded"``, ``"no_policies_configured"`` or
        ``"policies_unavailable"``. An unclassified state (only possible if
        the engine gains a member) reports as unavailable, because an
        unrecognised state is not evidence of enforcement.
    """
    return STATE_LABELS.get(state, "policies_unavailable")


def is_governed(state: PolicyLoadState) -> bool:
    """Whether tool calls in this state are actually checked against policy.

    Args:
        state: The engine's load state.

    Returns:
        ``True`` for ``enforcing`` and ``stale_cache``.
    """
    return state in POLICIES_LOADED


def is_unavailable(state: PolicyLoadState) -> bool:
    """Whether nothing is enforced *and* that is a fault to be fixed.

    This is the predicate the enforce decision turns on: ``True`` means a
    session with ``enforce=True`` must deny rather than allow unchecked.

    Args:
        state: The engine's load state.

    Returns:
        ``True`` for ``unavailable``, and for any state this module does not
        recognise.
    """
    return not is_governed(state) and state not in NO_POLICIES_CONFIGURED


def undeterminable(detail: str) -> LoadOutcome:
    """Build the outcome for "the policy state could not be established".

    The boundary that keeps a parse failure from becoming an allow verdict.
    Anything that goes wrong while determining policy state resolves to this,
    which is ``policies_unavailable`` — a deny under ``enforce`` and an
    ``UNCHECKED`` log line in monitor mode — rather than reaching
    ``handle_hook``'s catch-all, which returns ``{}`` and permits the call.

    Args:
        detail: What went wrong, named concretely enough to act on.

    Returns:
        An unavailable :class:`LoadOutcome`.
    """
    return LoadOutcome(
        status=PolicyStatus(
            load_state=PolicyLoadState.unavailable,
            source=PolicySourceKind.disk_cache.value,
        ),
        cause=UnavailableCause.undeterminable,
        detail=detail,
    )


def unreadable_cache(path: object, exc: BaseException) -> LoadOutcome:
    """Build the outcome for a cache file that exists and cannot be parsed.

    Args:
        path: The cache path, for the message.
        exc: What the parse raised.

    Returns:
        An unavailable :class:`LoadOutcome` naming the file.
    """
    return LoadOutcome(
        status=PolicyStatus(
            load_state=PolicyLoadState.unavailable,
            source=PolicySourceKind.disk_cache.value,
        ),
        cause=UnavailableCause.unreadable_cache,
        detail=f"{path} ({type(exc).__name__}: {exc})",
    )


def agent_mismatch(
    configured: str | None,
    served: Iterable[str | None],
    *,
    agent_key: str = "",
    source: PolicySourceKind = PolicySourceKind.disk_cache,
) -> LoadOutcome | None:
    """Return the outcome for a policy set served for another agent, if it is one.

    Check served-agent binding before every evaluation. The engine applies a
    policy only when its ``agent_id`` is null or the evaluated agent's, so a
    set served for another agent is a set none of whose agent-specific
    policies apply; evaluating it anyway is an allow reported as enforcement.

    Args:
        configured: The ``agent_id`` this kyvvu-claude config names, which is
            what every hook evaluates under. ``None``, ``""`` or anything but
            a string is always a mismatch: nothing is evaluated under an empty
            or unusable id.
        served: Every agent the set is known to be for -- the recorded or
            learned served id and the agents its policies name. ``None``
            entries are ignored; an iterable of none names no agent, which is
            never a mismatch for a configured id (every policy applies).
        agent_key: The ``agent_key`` the set was fetched under, for the
            message.
        source: Where the set came from, for the status.

    Returns:
        An unavailable :class:`LoadOutcome` with
        :attr:`UnavailableCause.agent_mismatch` and a detail naming both ids,
        or ``None`` when the set is for *configured*.
    """
    named = sorted({agent for agent in served if agent is not None})
    # A hand-edited config can hold any JSON value here; only a non-empty
    # string is an agent to evaluate for.
    if isinstance(configured, str) and configured:
        foreign = [agent for agent in named if agent != configured]
        if not foreign:
            return None
        key = f" (agent_key {agent_key!r})" if agent_key else ""
        listed = ", ".join(repr(agent) for agent in foreign)
        detail = (
            f"the policy set was served for agent_id {listed}{key}; this "
            f"kyvvu-claude config names agent_id {configured!r}"
        )
    else:
        detail = (
            f"this kyvvu-claude config names no agent_id ({configured!r}), so "
            "there is no agent to evaluate tool calls for"
        )
    return LoadOutcome(
        status=PolicyStatus(load_state=PolicyLoadState.unavailable, source=source.value),
        cause=UnavailableCause.agent_mismatch,
        detail=detail,
    )


def _cause_for(
    status: PolicyStatus,
    envelope: PolicyCacheEnvelope,
    *,
    trusted: bool,
) -> UnavailableCause | None:
    """Diagnose a completed cache load.

    Args:
        status: What the engine made of the set.
        envelope: The cache the set came from.
        trusted: Whether the envelope is believed to describe reality. ``False``
            when a fetch outcome could not be written to it.

    Returns:
        The cause, or ``None`` when there is nothing to diagnose.
    """
    if status.registration_blocked:
        return UnavailableCause.registration_blocked
    if not is_unavailable(status.load_state):
        return None
    if not trusted:
        return UnavailableCause.no_usable_cache
    if envelope.present and envelope.outcome is FetchOutcome.client_upgrade_required:
        return UnavailableCause.client_upgrade_required
    if envelope.present and envelope.outcome is FetchOutcome.failed:
        return UnavailableCause.recorded_fetch_failure
    return UnavailableCause.no_usable_cache


def load_from_cache(
    runner: Any,
    envelope: PolicyCacheEnvelope,
    *,
    agent_id: str | None,
    max_age_seconds: float = 0.0,
    trusted: bool = True,
    detail: str | None = None,
) -> LoadOutcome:
    """Load *envelope* into *runner* and diagnose the result.

    The single place the cache becomes runner state, shared by the
    ``PreToolUse`` hook and ``kyvvu-claude status`` so the two can never
    disagree about whether a session is governed.

    Both arguments to :meth:`~kyvvu_engine.io.runner.KyvvuRunner.load_policies`
    are deliberate:

    ``source`` is :attr:`PolicySourceKind.disk_cache` because that is where
    these policies came from. A cache read is the *designed* source for a hook
    process — HTTP is deliberately kept off the hot path — not a degraded
    fallback, so the label describes provenance and implies nothing about
    health.

    ``stale`` is the envelope's recorded fetch outcome, not the fact that this
    is a cache. Staleness is a property of the load: a cache written by a
    successful fetch *is* what the source last said, so a ``PreToolUse`` read
    of it reports ``enforcing``, not ``stale_cache``. Passing ``stale=True``
    just for being a cache would put every single tool call of every healthy
    session into ``stale_cache`` and drain the state of meaning. When the
    recorded outcome is a failure — or unknown, which is not a success — the
    set genuinely is older than its source and ``stale_cache`` is exactly
    right.

    An empty successful answer is retained just like a non-empty set,
    reporting ``stale_cache`` after an outage regardless of its age. A failed
    fetch with no prior answer is unavailable, even if it wrote an empty
    envelope recording the failure.

    **The set must be for the configured agent**. The cache is
    machine-wide and the hooks evaluate under *agent_id*, so before anything
    is loaded the envelope's agent -- the one recorded by the writer, and
    every agent its policies name, which is all an envelope from before served-agent binding
    has -- is compared with it (:func:`agent_mismatch`). A set for another
    agent is not loaded: it is reported unavailable, which denies under
    ``enforce``. A set that is for it is loaded with ``served_agent_id``, so
    the runner's own binding refuses any other ``agent_id`` in this
    process too.

    Args:
        runner: The ``KyvvuRunner`` to populate.
        envelope: The cache contents to load.
        agent_id: The ``agent_id`` this kyvvu-claude config names, which the
            hooks evaluate under. Required, and deliberately without a
            default: a caller that could leave it out could skip the check.
        max_age_seconds: Legacy freshness window accepted for compatibility.
            An outage retains the last good answer regardless of its age.
        trusted: ``False`` when this envelope may not describe reality — a
            fetch outcome that could not be written to it, for instance. Such
            an envelope is never treated as current, so an obsolete "the
            source said none" cannot authorise an allow.
        detail: Extra context for the operator-facing message.

    Returns:
        The resulting :class:`LoadOutcome`.
    """
    mismatch = agent_mismatch(
        agent_id,
        {envelope.agent_id, *named_agent_ids(envelope.policies)},
        agent_key=envelope.agent_key,
    )
    if mismatch is not None:
        return mismatch
    current = envelope.is_current and trusted
    if not envelope.policies and not (
        trusted and (current or envelope.answered_at is not None)
    ):
        status = PolicyStatus(
            load_state=PolicyLoadState.unavailable,
            source=PolicySourceKind.disk_cache.value,
        )
        return LoadOutcome(
            status=status, cause=_cause_for(status, envelope, trusted=trusted), detail=detail,
        )
    try:
        status = runner.load_policies(
            envelope.policies,
            source=PolicySourceKind.disk_cache,
            stale=not current,
            stale_cause=(
                StaleCause.client_upgrade_required
                if envelope.outcome is FetchOutcome.client_upgrade_required
                else StaleCause.fetch_failed
            ),
            served_agent_id=envelope.served_agent_id,
        )
    except PolicyLoadError as exc:
        # The engine refused the whole set and loaded nothing. This is
        # the boundary that keeps that from becoming an exception in a hook
        # process, whose handler converts any exception into an allow: it is
        # reported as unavailable, which denies under ``enforce``.
        return LoadOutcome(
            status=PolicyStatus(
                load_state=PolicyLoadState.unavailable,
                source=PolicySourceKind.disk_cache.value,
            ),
            cause=UnavailableCause.unloadable_set,
            detail="; ".join(exc.errors) if exc.errors else str(exc),
        )
    except ValueError as exc:
        # The recorded served agent_id is outside the identifier grammar, and
        # the runner refused it before loading anything: a corrupt cache.
        return LoadOutcome(
            status=PolicyStatus(
                load_state=PolicyLoadState.unavailable,
                source=PolicySourceKind.disk_cache.value,
            ),
            cause=UnavailableCause.unreadable_cache,
            detail=f"{type(exc).__name__}: {exc}",
        )
    return LoadOutcome(
        status=status,
        cause=_cause_for(status, envelope, trusted=trusted),
        detail=detail,
        stale_answer=not current,
    )


def enforcing(status: PolicyStatus, *, cause: UnavailableCause | None = None,
              detail: str | None = None) -> LoadOutcome:
    """Wrap a status the runner produced itself (a live fetch) as an outcome.

    Args:
        status: The runner's status after its own load.
        cause: A diagnosis to attach, such as
            :attr:`UnavailableCause.cache_not_persisted` for a fetch whose
            result could not be cached.
        detail: The concrete thing to name.

    Returns:
        The :class:`LoadOutcome` for that status. A blocked registration takes
        precedence over *cause*: it is what decides the verdict.
    """
    if status.registration_blocked:
        cause = UnavailableCause.registration_blocked
    return LoadOutcome(status=status, cause=cause, detail=detail)


def summary(outcome: LoadOutcome) -> str:
    """Describe the policy set in one short phrase, for a status banner.

    Replaces ``"{n} loaded"``, which said ``"0 loaded"`` in three unrelated
    situations.

    Args:
        outcome: The load outcome to describe.

    Returns:
        A phrase such as ``"3 loaded"`` or ``"NONE LOADED (policies
        unavailable)"``.
    """
    status = outcome.status
    state = status.load_state
    if outcome.registration_blocked:
        return f"{status.policy_count} loaded, REGISTRATION BLOCKED"
    if state is PolicyLoadState.enforcing:
        return f"{status.policy_count} loaded"
    if state is PolicyLoadState.stale_cache:
        if status.stale_cause is StaleCause.client_upgrade_required:
            return f"{status.policy_count} loaded (kyvvu-claude too old to refresh them)"
        return f"{status.policy_count} loaded (cache not refreshed)"
    if state is PolicyLoadState.none_configured:
        if outcome.stale_answer:
            return "none configured for this agent (cache not refreshed)"
        return "none configured for this agent"
    if outcome.cause is UnavailableCause.unloadable_set:
        return "NONE LOADED (the policy set cannot be loaded)"
    if outcome.cause is UnavailableCause.client_upgrade_required:
        return "NONE LOADED (kyvvu-claude is too old for this platform)"
    if outcome.cause is UnavailableCause.agent_mismatch:
        return "NONE APPLIED (the policy set is for another agent)"
    return "NONE LOADED (policies unavailable)"


def _detail_suffix(outcome: LoadOutcome) -> str:
    """Render :attr:`LoadOutcome.detail` as a trailing sentence, or ``""``."""
    return f" Detail: {outcome.detail}." if outcome.detail else ""


def enforcement_warning(outcome: LoadOutcome) -> str | None:
    """Return the warning line for a session that is not, or will not be, governed.

    Produced for the ``policies_unavailable`` states — nothing is enforced and
    something is broken — and for a governed session whose policy cache could
    not be written, because *that* session is fine and every hook process after
    it will not be.

    Each cause gets its own remedy, and none of them asserts a fact it does not
    have. In particular only ``recorded_fetch_failure`` may mention the network
    and the credentials; the first round of this change said "the last policy
    fetch did not succeed" even when the fetch had succeeded and only the cache
    write had failed.

    Args:
        outcome: The load outcome to describe.

    Returns:
        A single line beginning ``NOT ENFORCING`` (or ``WILL STOP ENFORCING``
        for the not-persisted case), or ``None`` when the session is governed
        and its cache is intact, or legitimately empty.
    """
    cause = outcome.cause
    if cause is UnavailableCause.cache_not_persisted and outcome.governed:
        return (
            "WILL STOP ENFORCING: the policy set was fetched and is being "
            "applied right now, but it could NOT be written to the policy "
            "cache, and every tool call is checked from that cache. Following "
            "tool calls will not be able to check policy."
            + _detail_suffix(outcome)
        )
    if not outcome.unavailable:
        return None
    if outcome.registration_blocked:
        blocked_by = ", ".join(outcome.status.registration_blocked_by)
        return (
            "NOT ENFORCING: this agent's registration is BLOCKED by policy "
            f"({blocked_by}), so no tool call may run. Change the agent's "
            "registration or the policy, and start a new session."
            + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.agent_mismatch:
        return (
            "NOT ENFORCING: the cached policy set was served for ANOTHER agent "
            "than the one this kyvvu-claude config names, so none of that "
            "agent's policies would apply and no tool call is being checked. "
            "Run 'kyvvu-claude setup' to register this machine again and fetch "
            "its policies; 'kyvvu-claude status' shows both agent ids."
            + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.unloadable_set:
        return (
            "NOT ENFORCING: the policy set for this agent was REJECTED as "
            "unloadable, so none of it is being applied. No tool call is "
            "being checked. Fix the policy definitions named below and run "
            "'kyvvu-claude refresh'." + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.client_upgrade_required:
        return (
            "NOT ENFORCING: the platform refused this kyvvu-claude as too old "
            "and no cached policy set is available, so no tool call is being "
            f"checked. {upgrade_remedy()}" + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.recorded_fetch_failure:
        return (
            "NOT ENFORCING: the last recorded policy fetch did not succeed "
            "and no usable cached set was available, so no tool call is being "
            "checked. Check the API URL, the API key and network "
            "reachability, then run 'kyvvu-claude refresh'."
            + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.unreadable_cache:
        return (
            "NOT ENFORCING: the policy cache could not be read, so no tool "
            "call is being checked. Delete it and start a new session, or run "
            "'kyvvu-claude refresh', to rebuild it."
            + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.cache_not_persisted:
        return (
            "NOT ENFORCING: the policy cache could not be written, so no tool "
            "call is being checked. Make the kyvvu-claude config directory "
            "writable, then run 'kyvvu-claude refresh'."
            + _detail_suffix(outcome)
        )
    if cause is UnavailableCause.undeterminable:
        return (
            "NOT ENFORCING: the policy state could not be determined, so no "
            "tool call is being checked. Run 'kyvvu-claude status', and "
            "'kyvvu-claude refresh' to rebuild the cache."
            + _detail_suffix(outcome)
        )
    return (
        "NOT ENFORCING: no policy cache recording a successful fetch is "
        "available to this process, so no tool call is being checked. Start a "
        "new session to fetch, or run 'kyvvu-claude refresh'. An unwritable "
        "kyvvu-claude config directory is one cause."
        + _detail_suffix(outcome)
    )


def session_notice(outcome: LoadOutcome, *, enforce: bool) -> str | None:
    """Return the line a session banner should LEAD with, if any.

    A banner that opens "Compliance monitoring active" while nothing is being
    checked is the exact reassurance non-enforcement reporting exists to remove, and that applies to
    a legitimately empty organisation too — the state is benign, but "nothing
    is being checked" is still the headline fact about the session.

    Args:
        outcome: The load outcome to describe.
        enforce: Whether this session blocks violations, which decides whether
            the consequence is a denial or an unchecked call.

    Returns:
        The leading line, or ``None`` for a governed session with an intact
        cache.
    """
    warning = enforcement_warning(outcome)
    if warning is not None:
        if enforce:
            # Enforce mode turns this state into a denial of every tool call,
            # so the session has to be told at the top rather than discovering
            # it one refused call at a time.
            return (
                f"{warning} Enforce mode is on, so tool calls will be DENIED "
                "until this is fixed."
            )
        return warning
    if (
        outcome.state is PolicyLoadState.stale_cache
        and outcome.status.stale_cause is StaleCause.client_upgrade_required
    ):
        return (
            "UPGRADE REQUIRED: the platform refused this kyvvu-claude as too "
            f"old, so the {outcome.status.policy_count} cached policies are "
            f"still enforced but will not be refreshed. {upgrade_remedy()}"
        )
    if outcome.state is PolicyLoadState.none_configured:
        note = " (from a cache that could not be refreshed)" if outcome.stale_answer else ""
        return (
            f"No policies are configured for this agent{note}, so no tool "
            "call is being checked. This is not a failure — assign a manifest "
            "or create a policy to start enforcing. Tool calls are ALLOWED in "
            "both monitor and enforce mode."
        )
    return None


def unchecked_reason(outcome: LoadOutcome) -> str:
    """Return the short reason recorded against an unchecked tool call.

    Args:
        outcome: The load outcome to describe.

    Returns:
        A compact ``state=…`` phrase for the session log.
    """
    cause = f", cause={outcome.cause.value}" if outcome.cause is not None else ""
    name = "registration_blocked" if outcome.registration_blocked else label(outcome.state)
    return f"{name} (state={outcome.state.value}{cause})"


def deny_reason(outcome: LoadOutcome) -> str:
    """Return the user-facing reason for refusing a call we could not check.

    Args:
        outcome: The load outcome to describe.

    Returns:
        The ``permissionDecisionReason`` text.
    """
    warning = enforcement_warning(outcome) or ""
    if outcome.registration_blocked:
        return (
            f"[kyvvu] Denied because this agent's registration is blocked by "
            f"policy. {warning} Run 'kyvvu-claude status' to see why."
        )
    return (
        f"[kyvvu] Denied because policy could not be applied. {warning} "
        "Enforce mode is on, so an unchecked tool call is refused rather "
        "than allowed. Run 'kyvvu-claude status' to see why, or switch to "
        "monitor mode to continue unchecked."
    )
