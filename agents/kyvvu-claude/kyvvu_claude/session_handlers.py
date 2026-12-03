"""Claude session handlers executed by the event endpoint inside kyvvu-serve.

The console hook imports only hooks.py, which forwards unchanged events.
Task identity, transcript cursors, spawn links and pending approvals belong
here in the sidecar process. Offline callers may exercise the unbound
handlers with their own runner; the installed endpoint binds the serve's
single resident runner and client before dispatching any event.
"""

from __future__ import annotations

from kyvvu_templates.limits import MappingError

import json
import os
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from kyvvu_engine import (
    KyvvuClientUpgradeRequired,
    PolicyLoadState,
    PolicySourceKind,
    upgrade_message,
)

from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation
from kyvvu_claude.agent import platform_client
from kyvvu_claude import policy_cache, policy_state, session_log
from kyvvu_claude import session as session_mod
from kyvvu_claude.mapper import make_task_behavior
from kyvvu_claude.policy_cache import FetchOutcome
from kyvvu_claude.secure_storage import secure_tree
from kyvvu_claude import serve_hooks
from kyvvu_claude import serve_process
from kyvvu_claude.serve_client import ServeClient, ServeError, ServeRejected, ServeUnreachable

resident_runner: Any | None = None

if TYPE_CHECKING:  # pragma: no cover - typing only
    from kyvvu_claude.policy_state import LoadOutcome

# Claude Code tool names that spawn a sub-agent. A PostToolUse for one of these
# on the parent transcript marks the most-recent spawn step, used to wire the
# parent->child back-reference for sub-agent steps (issue #237).
#
# Spawn back-reference lifecycle (no direct spawn-step ref in the payload):
#   1. PostToolUse(Agent/Task) sets state.last_spawn_step (persisted state field).
#   2. SubagentStart enqueues it via state.note_spawn(last_spawn_step).
#   3. The sub-agent's first inner step claims it via state.link_spawn(tag),
#      stamping that tag's steps with the parent spawn step (recency linkage).
_SPAWN_TOOLS = frozenset({"Agent", "Task"})


def _load_policy_cache(config_dir: Path | None = None) -> list[dict[str, Any]]:
    """Load just the policy list from the disk cache file.

    The narrow view of :func:`kyvvu_claude.policy_cache.read`, kept for callers
    that only want the policies and not the fetch outcome around them (the
    ``policies`` table and the registration-policy evaluation in the CLI).
    Anything deciding whether a session is *governed* wants the envelope, not
    this: a bare list cannot distinguish an empty source from a failed fetch,
    which is the whole of #414.

    A *missing* cache legitimately means "no policies yet" and returns ``[]``.
    An *unreadable or malformed* cache does not: it means the policies that
    should be enforced are unknown. Swallowing that into ``[]`` would make a
    corrupt file indistinguishable from a clean slate, and a caller treating an
    empty set as "nothing to enforce" turns that into a silent allow. So
    corruption raises and the caller reports it.

    Args:
        config_dir: Override for the config directory.

    Returns:
        List of policy dicts; empty when the cache file does not exist.

    Raises:
        ValueError: If the cache exists but cannot be read or parsed, or does
            not hold a list of policy objects.
    """
    return policy_cache.read(config_dir).policies


def _cache_revision(config_dir: Path | None = None) -> tuple[int, int] | None:
    """Identify the cache file replaced by the client's atomic write."""
    try:
        stat = policy_cache.cache_path(config_dir).stat()
    except OSError:
        return None
    return stat.st_dev, stat.st_ino


def _load_runner_policies(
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
            than let it reach ``handle_hook`` — see :func:`_policy_outcome`.
    """
    return evaluation.load_runner_policies(
        runner,
        config_dir,
        agent_id=agent_id,
        fetch_from_api=fetch_from_api,
        trusted=trusted,
    )


def _policy_outcome(
    runner: Any,
    config_dir: Path | None = None,
    *,
    agent_id: str | None,
    fetch_from_api: bool,
    trusted: bool = True,
) -> LoadOutcome | None:
    """Determine the policy state, converting **any** failure into a verdict.

    This is the boundary, and it is the whole shape of the fix for a class of
    defect rather than one instance of it. ``handle_hook`` converts any
    exception into ``{}`` — an allow verdict — so every byte this package
    parses on the way to a policy decision is a potential fail-open, and the
    cache is a file any process running as the user can write. The result was
    that a *missing* cache denied while a *corrupt* one allowed: the feature
    was bypassable by supplying worse evidence.

    Nothing here re-raises. An unreadable cache, a hostile timestamp, a policy
    list holding strings, a loader that trips over a junk provenance field —
    all of them resolve to ``policies_unavailable``, which denies under
    ``enforce`` and logs ``UNCHECKED`` in monitor mode. That is the honest
    answer in every one of those cases: we do not know whether this call is
    permitted.

    The stderr notice is kept, and kept *specific*, because the states are
    repaired differently — but it is now a notice rather than the only signal
    before an allow.

    Args:
        runner: The ``KyvvuRunner`` to populate.
        config_dir: Override for the config directory.
        agent_id: The ``agent_id`` the config names (#853).
        fetch_from_api: Whether to attempt a live API fetch.
        trusted: Whether the cache is believed to describe reality.

    Returns:
        A :class:`~kyvvu_claude.policy_state.LoadOutcome`. ``None`` only if
        even building that object failed, which callers must treat as
        ``policies_unavailable`` — :func:`_unenforced_verdict` does.
    """
    from kyvvu_claude import policy_state

    try:
        return _load_runner_policies(
            runner,
            config_dir,
            agent_id=agent_id,
            fetch_from_api=fetch_from_api,
            trusted=trusted,
        )
    except Exception as exc:  # noqa: BLE001 — a verdict, never an exception
        path = policy_cache.cache_path(config_dir)
        print(
            f"kyvvu: FAILED to determine the policy state "
            f"({type(exc).__name__}: {exc}). Tool calls are NOT being checked "
            f"against policy, and are DENIED in enforce mode. Delete {path} "
            "and start a new session to force a clean re-fetch.",
            file=sys.stderr,
        )
        try:
            if isinstance(exc, ValueError):
                return policy_state.unreadable_cache(path, exc)
            return policy_state.undeterminable(f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001 — the verdict must survive anything
            return None


def _report_policy_state(outcome: LoadOutcome | None, log_file: Path | None = None) -> None:
    """Record that this session is not enforcing anything, without ever raising.

    The engine already announces the outcome on stderr once per process
    (:meth:`KyvvuRunner.signal_policy_state`, reached through
    :meth:`KyvvuRunner.load_policies`). This adds the durable half: a line in
    the session log, which is what an operator reads afterwards and what
    ``kyvvu-claude`` writes its ``UNCHECKED`` verdicts into.

    Silent when the session is governed, and when the source simply has no
    policies at ``SessionStart`` — that is worth a banner, not a permanent
    audit entry per session.

    Subject to the same rule as every reporting helper here: reachable
    from the enforcement path, where any exception becomes an allow verdict, so
    it must be incapable of throwing.

    Args:
        outcome: The load outcome, or ``None`` when even that could not be
            built — which is itself worth a line.
        log_file: The caller's session-log path.
    """
    try:
        from kyvvu_claude import policy_state

        if outcome is None:
            session_log.log_session_event(
                "not_enforcing",
                "policies_unavailable (the policy state could not be determined)",
                log_file,
            )
            return
        warning = policy_state.enforcement_warning(outcome)
        if warning is None:
            return
        session_log.log_session_event(
            "not_enforcing",
            f"{policy_state.unchecked_reason(outcome)}: {warning}",
            log_file,
        )
    except Exception:  # noqa: BLE001, S110 - must never break enforcement
        pass


def _log_quietly(writer: Callable[..., None], *args: Any) -> None:
    """Call a session-log *writer*, swallowing any failure.

    A full disk must not turn a considered verdict into ``handle_hook``'s
    catch-all allow. The audit line is the thing that can be lost here; the
    verdict is not.

    Args:
        writer: A :mod:`kyvvu_claude.session_log` writer function.
        *args: Its positional arguments, ``log_file`` last.
    """
    try:
        writer(*args)
    except Exception:  # noqa: BLE001, S110 - must never break enforcement
        pass


#: The verdict text used when even the explanation could not be composed. It
#: says less than :func:`~kyvvu_claude.policy_state.deny_reason`, but a deny
#: with a thin reason is still a deny — and this branch exists so that a
#: formatting failure cannot silently invert one into an allow.
_DENY_FALLBACK_REASON = (
    "[kyvvu] Denied: policy could not be applied to this tool call, and "
    "enforce mode is on. Run 'kyvvu-claude status' to see why."
)


def _failure_deny(reason: str) -> dict[str, Any]:
    """Deny a tool call when kyvvu could not finish its check."""
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": f"[kyvvu] Check failed: {reason}",
        }
    }


def _unenforced_verdict(
    outcome: LoadOutcome | None,
    *,
    enforce: bool,
    tool_name: str,
    summary: str,
    log_file: Path | None,
) -> dict[str, Any]:
    """Decide and record the verdict for a call no policy set was applied to.

    Three outcomes, from the two states in which nothing is enforced:

    - ``policies_unavailable`` with ``enforce=True`` — **deny.** The session
      cannot tell whether the call is permitted, so it refuses instead of
      allowing it unchecked (#414's tie-in to #413).
    - ``policies_unavailable`` in monitor mode — allow, logged ``UNCHECKED``.
    - ``no_policies_configured`` — allow, logged ``UNCHECKED``, in **both**
      modes. Denying here would make a legitimately empty organisation
      unusable.

    ``UNCHECKED`` rather than ``ALLOWED`` is the point of the log line:
    "ALLOWED" reads as "checked and permitted", which is exactly the claim
    this session cannot make.

    **This function cannot raise.** It is on the enforcement path, where
    ``handle_hook`` converts any exception into ``{}`` — an allow verdict — so
    an exception while *reporting* non-enforcement would turn an intended deny
    into a permit. Everything that can fail (the log write, the message
    composition) is guarded, and the guard's fallback preserves the verdict
    rather than the prose.

    Args:
        outcome: The load outcome. ``None`` means the state could not be
            determined at all, which takes the ``policies_unavailable``
            branch — an unrecognised failure is not evidence of enforcement.
        enforce: Whether this session blocks violations.
        tool_name: The Claude Code tool about to run.
        summary: Short description of the tool input, for the log.
        log_file: The caller's session-log path.

    Returns:
        A ``PreToolUse`` hook response: a deny decision, or ``{}`` for allow.
    """
    try:
        from kyvvu_claude import policy_state

        if outcome is None:
            unavailable, note, reason = (
                True,
                "policies_unavailable (state undeterminable)",
                _DENY_FALLBACK_REASON,
            )
        else:
            unavailable = outcome.unavailable
            note = policy_state.unchecked_reason(outcome)
            reason = policy_state.deny_reason(outcome) if unavailable else ""
    except Exception:  # noqa: BLE001 — must never break enforcement
        # An unrecognisable state is not evidence of enforcement, so it takes
        # the same branch an unavailable one does.
        unavailable, note, reason = True, "unknown policy state", _DENY_FALLBACK_REASON

    if unavailable and enforce:
        _log_quietly(
            session_log.log_blocked,
            tool_name,
            summary,
            "<policies unavailable>",
            "critical",
            log_file,
        )
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason or _DENY_FALLBACK_REASON,
            }
        }

    _log_quietly(session_log.log_unchecked, tool_name, summary, note, log_file)
    return {}


def _mark_cache_untrusted(session_id: str, config_dir: Path | None = None) -> None:
    """Record on the session that the policy cache may be obsolete.

    Never raises. It runs on ``SessionStart``, where a failure to write the
    flag is not allowed to stop the session — the flag is a *tightening*, and
    losing it degrades to the behaviour of a session that never learned
    anything, not to a crash.

    Args:
        session_id: The Claude Code session identifier.
        config_dir: Override for the config directory.
    """
    try:
        with session_mod.mutate_session(session_id, config_dir) as state:
            state.policy_cache_untrusted = True
    except Exception:  # noqa: BLE001, S110 - a tightening, not a requirement
        pass


def _session_banner(
    outcome: LoadOutcome | None,
    *,
    task_id: str,
    mode: str,
    enforce: bool,
    ungoverned_reason: str | None = None,
) -> str:
    """Compose ``additionalContext`` for ``SessionStart``, without ever raising.

    The notice **leads**. Buried as one of four comma-separated fields, "0
    loaded" read as a fact about a healthy session rather than as the notice
    that nothing at all is being checked (#414) — and "Compliance monitoring
    active" as the opening line of an ungoverned session is the precise
    reassurance this issue exists to remove, including for a legitimately
    empty organisation.

    Wrapped because this is the last unguarded formatting on the path and it
    formats *the warning itself*: an exception here would cost the whole
    ``additionalContext``, which is the only channel a Claude Code user
    reliably sees.

    Args:
        outcome: The load outcome, or ``None`` when it could not be determined.
        task_id: This task's identifier.
        mode: ``"enforce"`` or ``"monitor"``.
        enforce: Whether this session blocks violations.
        ungoverned_reason: Why the session's serve never started, when
            ``fail_mode=open`` let the session begin anyway. The notice
            **leads**, above the body: this session has no engine history,
            so "Compliance monitoring active" must not be its first line.

    Returns:
        The banner text; a minimal but honest fallback if composing it failed.
    """
    try:
        from kyvvu_claude import policy_state

        if ungoverned_reason is not None:
            return (
                "[kyvvu] NOT ENFORCING: the session's kyvvu-serve could not "
                "be started, so no tool call is being checked "
                f"({ungoverned_reason}). Task: {task_id}. Mode: {mode}."
            )
        if outcome is None:
            return (
                "[kyvvu] NOT ENFORCING: the policy state could not be "
                "determined, so no tool call is being checked. Run "
                f"'kyvvu-claude status'. Task: {task_id}. Mode: {mode}."
            )
        body = (
            f"[kyvvu] Compliance monitoring active. "
            f"Task: {task_id}. "
            f"Policies: {policy_state.summary(outcome)}. "
            f"Mode: {mode}."
        )
        notice = policy_state.session_notice(outcome, enforce=enforce)
        if notice is None:
            return body
        return f"[kyvvu] {notice}\n{body}"
    except Exception:  # noqa: BLE001 — must never cost the whole banner
        return (
            "[kyvvu] Compliance monitoring active, but the policy state could "
            f"not be described. Task: {task_id}. Mode: {mode}. Run "
            "'kyvvu-claude status'."
        )


@dataclass(frozen=True)
class RefreshResult:
    """What a manual policy refresh actually achieved.

    A single ``int`` could not express it, and collapsing the cases is how
    ``refresh`` came to report "the failure has been recorded" at the exact
    moment nothing could be recorded. Three independently true or false facts:

    Attributes:
        count: Policies fetched, or ``-1`` when the fetch did not succeed.
            Kept in this shape because it is what the CLI printed before.
        fetched: Whether the API answered with a usable policy list.
        persisted: Whether the answer reached the on-disk cache. A fetch can
            succeed and fail to persist, and that combination governs the
            *current* process while leaving every later hook process
            ungoverned — so it is neither a success nor a fetch failure and
            must not be reported as either.
        error: A short description of what went wrong, when something did.
    """

    count: int = -1
    fetched: bool = False
    persisted: bool = False
    error: str | None = None


def _refresh_policies(config: config_mod.Config, config_dir: Path | None = None) -> RefreshResult:
    """Fetch through the shared client, which writes the one cache envelope."""
    revision = _cache_revision(config_dir)
    try:
        fetched = platform_client(config, config_dir).fetch_policies()
    except KyvvuClientUpgradeRequired as exc:
        try:
            held = len(policy_cache.read(config_dir).policies)
        except ValueError:
            held = 0
        error = upgrade_message(exc.info, None, enforcing=held, source="disk_cache")
        outcome = FetchOutcome.client_upgrade_required
    except Exception as exc:
        error = str(exc)
        outcome = FetchOutcome.failed
    else:
        return RefreshResult(
            count=len(fetched.policies),
            fetched=True,
            persisted=fetched.persisted,
            error=None
            if fetched.persisted
            else (f"the policies were fetched but could not be cached at {policy_cache.cache_path(config_dir)}"),
        )

    try:
        recorded = policy_cache.read(config_dir).outcome is outcome
    except ValueError:
        recorded = False
    return RefreshResult(
        fetched=False,
        persisted=recorded and _cache_revision(config_dir) != revision,
        error=error,
    )


def _project_root(event: dict[str, Any]) -> str:
    """The session's project directory, or the current directory.

    A hook event's ``cwd`` is the session's project root (Claude Code sets it
    to where the session started); the transcript path is not used, because a
    symlinked transcript directory must not leak into the trust boundary the
    serve builds its paths under.
    """
    cwd = event.get("cwd")
    if isinstance(cwd, str) and cwd:
        return os.path.realpath(cwd)
    return os.path.realpath(os.getcwd())


def _tool_summary(tool_name: str, tool_input: dict[str, Any]) -> str:
    """Build a short summary string for the session log."""
    if tool_name == "Bash":
        cmd = str(tool_input.get("command", ""))
        return cmd[:80] if len(cmd) > 80 else cmd
    if tool_name in ("Read", "Edit", "Write"):
        return str(tool_input.get("file_path", ""))[:120]
    if tool_name == "Glob":
        return str(tool_input.get("pattern", ""))[:80]
    if tool_name == "Grep":
        return str(tool_input.get("pattern", ""))[:80]
    if tool_name == "WebFetch":
        return str(tool_input.get("url", ""))[:120]
    if tool_name == "WebSearch":
        return str(tool_input.get("query", ""))[:80]
    # Generic fallback
    return json.dumps(tool_input, default=str)[:80]


# ---------------------------------------------------------------------------
# Serve routing (#1043/#1044)
# ---------------------------------------------------------------------------


def _served_session_active(session_id: str, config_dir: Path | None) -> bool:
    """Whether this session's tool hooks route through its own ``kyvvu-serve``.

    Only a session that went through a serve-routed SessionStart -- which is
    what leaves the serve's token and pid files behind -- has a serve. The
    token, not the socket, is the existence marker: a crashed serve unlinks
    its socket but leaves the token, and that is exactly the fail_mode case
    this gate must still route at the dead serve rather than fall back to any
    in-process runner. Re-deriving the verdict from a hook-side journal is
    the silent allow a dead serve with ``fail_mode=closed`` exists to
    prevent, and there is no journal any more.

    A session whose state names a task went through a SessionStart too, even
    with no token: one started by a previous kyvvu-claude version, whose
    serve -- if it had one -- is not this version's. It routes to the serve
    as well, which starts one and re-opens the recorded task on it, rather
    than leaving the session's calls unrecorded.
    """
    root = config_dir or config_mod.CONFIG_DIR
    if serve_process._paths(root, session_id).token.exists():
        return True
    state = session_mod.load_session(session_id, config_dir)
    return state is not None and bool(state.task_id)


def _serve_failure_verdict(
    cfg: config_mod.Config,
    exc: BaseException,
    *,
    session_id: str,
    config_dir: Path | None,
    tool_name: str,
    summary: str,
    log_file: Path | None,
) -> dict[str, Any]:
    """The verdict when the session's serve could not govern a tool call.

    ``fail_mode`` decides: the serve is the session's transport to its engine,
    and a serve that cannot apply the session's governance is exactly the
    failure ``fail_mode`` names -- ``closed`` refuses with the serve's log
    named, ``open`` allows unchecked, whatever ``enforce`` says. ``enforce``
    governs a verdict the engine *reached*; it does not reach into the case
    where no evaluation happened at all, which is what fail_mode exists for.
    """
    reason = (
        f"the session's kyvvu-serve did not take the call "
        f"({type(exc).__name__}: {exc}); see {serve_hooks._serve_log_hint(session_id, config_dir)}"
    )
    if cfg.fail_mode == "closed":
        _log_quietly(
            session_log.log_blocked,
            tool_name,
            summary,
            "<serve unavailable>",
            "critical",
            log_file,
        )
        return _failure_deny(reason)
    _log_quietly(session_log.log_unchecked, tool_name, summary, reason, log_file)
    return {}


def _evaluate_headless_effect(
    cfg: config_mod.Config,
    runner: Any,
    *,
    tool_name: str,
    tool_input: dict[str, Any],
    summary: str,
    log_file: Path | None,
) -> dict[str, Any]:
    """Evaluate one governed call in a hook that has no serve, and decide.

    A governed session without a serve still has its fetched policy set on
    disk -- the cache SessionStart wrote and the serve would have read. The
    set decides the call, exactly as it would on the serve: the hook maps the
    call to its intent behaviour, opens a throwaway task for it on the
    runner the outcome was loaded into, and classifies the engine's result
    through the one severity table the serve path and ``kyvvu-claude report``
    share. A ``deny``/``ask`` names the failed policy; an ``allow`` is
    unchecked, because the call bypassed the serve's record and export.

    An exception while evaluating (a runner fault, a mapper error) is the
    governed verdict: the session is supposed to be governed and its one
    evaluation failed, so it denies under ``enforce`` and is UNCHECKED in
    monitor mode.
    """
    from kyvvu_engine import ActionKind, EvalContext, compliant_action_id
    from uuid import uuid4

    from kyvvu_claude.agent import declared_tools
    from kyvvu_claude.mapper import make_task_behavior, map_tool_to_behavior

    agent_id = cfg.agent_id or ""
    task_id = f"headless-{uuid4().hex}"
    try:
        evaluation.record_behavior(
            runner,
            make_task_behavior(kind=ActionKind.task_start, task_id=task_id, seq=1, agent_id=agent_id),
            None,
        )
        behavior = map_tool_to_behavior(
            tool_name=tool_name,
            tool_input=tool_input,
            task_id=task_id,
            seq=2,
            agent_id=agent_id,
            template_path=cfg.template_file.strip() or None,
        )
        tool_use_id = tool_input.get("tool_use_id")
        behavior = behavior.model_copy(
            update={"action_id": (compliant_action_id(str(tool_use_id)) if tool_use_id else uuid4().hex)}
        )
        context = EvalContext(
            agent_id=agent_id,
            task_id=task_id,
            environment=cfg.environment,
            risk_classification=cfg.risk_classification,
            agent_allowed_tools=declared_tools(cfg),
        )
        _result, verdict = evaluation.evaluate_tool_call(runner, behavior, context, enforce=cfg.enforce)
    except MappingError:
        raise
    except Exception as exc:  # noqa: BLE001 -- one failed evaluation is the governed verdict
        # ``enforce`` decides, as it does for every unenforced call: a governed
        # session whose one evaluation failed cannot allow the call unchecked
        # under enforce, and allows it UNCHECKED in monitor mode (#414).
        reason = (
            "the session's kyvvu-serve is unavailable and its cached policies "
            "could not be applied to this call"
        )
        if cfg.enforce:
            _log_quietly(
                session_log.log_blocked, tool_name, summary,
                f"{type(exc).__name__}: {exc}", "critical", log_file,
            )
            return _failure_deny(reason)
        _log_quietly(session_log.log_unchecked, tool_name, summary, reason, log_file)
        return {}
    if verdict.decision == "allow":
        _log_quietly(
            session_log.log_unchecked,
            tool_name,
            summary,
            "allowed by the cached policy set (serve unavailable)",
            log_file,
        )
        return {}
    policy_name = verdict.policy_name or "unknown"
    severity = verdict.severity or "unknown"
    reason = f"[kyvvu] Blocked by policy: {policy_name} ({severity})"
    if verdict.decision == "deny":
        _log_quietly(session_log.log_blocked, tool_name, summary, policy_name, severity, log_file)
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    _log_quietly(session_log.log_unchecked, tool_name, summary, f"ask: {policy_name}", log_file)
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }


def _headless_pre_tool_use(
    cfg: config_mod.Config,
    event: dict[str, Any],
    config_dir: Path | None,
    log_file: Path | None,
) -> dict[str, Any]:
    """PreToolUse when no serve was ever started for the session.

    A hook delivered before SessionStart, a mid-session install, or a state a
    fixture wrote directly has no session serve to ask and no journal to fall
    back on. What governs the call is the session's cached policy state: a
    governed set is applied to the call (``_evaluate_headless_effect``), an
    empty source is UNCHECKED, and an unavailable one denies under ``enforce``
    (#414).
    """
    tool_name = str(event.get("tool_name", ""))
    raw_input = event.get("tool_input", {})
    tool_input = raw_input if isinstance(raw_input, dict) else {}
    summary = _tool_summary(tool_name, tool_input)
    runner = evaluation.build_runner(cfg, config_dir)
    outcome = _policy_outcome(
        runner, config_dir, agent_id=cfg.agent_id, fetch_from_api=False
    )
    governed = outcome is not None and outcome.governed
    if not governed:
        return _unenforced_verdict(
            outcome,
            enforce=cfg.enforce,
            tool_name=tool_name,
            summary=summary,
            log_file=log_file,
        )
    return _evaluate_headless_effect(
        cfg,
        runner,
        tool_name=tool_name,
        tool_input=tool_input,
        summary=summary,
        log_file=log_file,
    )


def _serve_pre_tool_use(
    event: dict[str, Any],
    cfg: config_mod.Config,
    session_id: str,
    config_dir: Path | None,
    log_file: Path | None,
) -> dict[str, Any]:
    """PreToolUse through the session's serve, with the fail_mode mapping.

    The serve owns the verdict, the intent it registers, and the record of
    the call; the hook persists nothing of it.
    """
    verdict: dict[str, Any]
    try:
        verdict = serve_hooks.serve_pre_tool_use(event, cfg, session_id, config_dir)
    except serve_hooks.ServeGovernanceFailed as exc:
        # The serve went away or refused the call: the fail_mode verdict, with
        # the serve's log named so the refusal is diagnosable.
        verdict = _serve_failure_verdict(
            cfg,
            exc,
            session_id=session_id,
            config_dir=config_dir,
            tool_name=str(event.get("tool_name", "")),
            summary=_tool_summary(str(event.get("tool_name", "")), event.get("tool_input", {})),
            log_file=log_file,
        )
    return verdict


def _serve_post_tool_use(
    event: dict[str, Any],
    cfg: config_mod.Config,
    session_id: str,
    config_dir: Path | None,
    log_file: Path | None,
) -> dict[str, Any]:
    """PostToolUse through the session's serve; a failure is logged, never a verdict."""
    try:
        serve_hooks.serve_post_tool_use(event, cfg, session_id, config_dir)
    except serve_hooks.ServeGovernanceFailed as exc:
        print(f"[kyvvu] {exc}", file=sys.stderr)
        _log_quietly(
            session_log.log_session_event,
            "serve_record_failed",
            f"{event.get('tool_name', '')}: {exc}",
            log_file,
        )
    return {}


def _start_session_serve(
    session_id: str,
    cfg: config_mod.Config,
    config_dir: Path | None,
) -> ServeClient:
    """Start the session's one ``kyvvu-serve`` and return it ready.

    Called on every SessionStart while the session lock is NOT held: a hook
    process per event cannot hold the session's state across the spawn's
    readiness wait without queuing every other hook of the session behind
    it. The spawn is exactly-once across concurrent SessionStarts (the
    claim marker makes the second one reuse), so a fresh start and a resume
    come through the same path -- a resume whose serve died gets a new one
    on the fresh state of the session it resumes.
    """
    if serve_hooks.resident_client is not None:
        return serve_hooks.resident_client
    try:
        return serve_process.ensure_started(session_id, cfg, config_dir or config_mod.CONFIG_DIR)
    except serve_process.StartRefused as exc:
        raise _SessionStartRefused(str(exc)) from exc


class _SessionStartRefused(Exception):
    """The session could not be started on its serve; carried to the response."""


def _session_serve_failed(reason: str, cfg: config_mod.Config) -> None:
    """Report a session whose task could not be opened on its serve.

    ``fail_mode`` decides, as it does for a serve that never started:
    ``closed`` refuses the session (raises :class:`_SessionStartRefused`);
    ``open`` lets it proceed ungoverned and the failure is reported to
    stderr. A task that never opened on the serve means the session's later
    ``/evaluate`` would 409, so proceeding under ``open`` is the configured
    trade-off, not a silent success.
    """
    if cfg.fail_mode == "closed":
        raise _SessionStartRefused(reason)
    print(f"[kyvvu] {reason}", file=sys.stderr)


def _record_task_start_on_serve(
    session_id: str,
    client: ServeClient,
    cfg: config_mod.Config,
    config_dir: Path | None,
    task_id: str,
) -> bool:
    """Open the session's task on its serve; the engine owns it from here.

    The ``task.start`` is sent through ``/record`` -- the serve refuses an
    ``/end_task`` for a task it never saw opened, so this pairing is what
    SessionEnd's close pairs with. Called BEFORE the new session state is
    published (the caller holds the session lock through the rotate
    transaction, which serializes concurrent SessionStarts), so a session
    file that exists always names a task already opened on the serve: the
    idempotent 409 "already open" is success, and no later hook is left
    re-priming a serve its own SessionStart never opened. A record that will
    not take is the configured ``fail_mode`` verdict, like a serve that
    never started.

    Args:
        session_id: The Claude Code session identifier.
        client: The session's serve.
        cfg: Current configuration.
        config_dir: Override for the config directory.
        task_id: The task to open.

    Returns:
        ``True`` when the task is open on the serve; ``False`` when the
        record did not take and ``fail_mode=open`` let the session start
        anyway.
    """
    boundary = _record_task_start_boundary_for_task(task_id, cfg)
    deadline = time.monotonic() + serve_process.READINESS_SECONDS
    while True:
        try:
            client.record(boundary, timeout=2.0)
            return True
        except ServeRejected as exc:
            # A 409 "already open" is the duplicate-record race's other
            # side: a concurrent SessionStart recorded the same task's
            # start on the serve they share. Opening an already-open task
            # is a no-op, so the record is idempotent and this hook
            # proceeds; any other rejection is the fail_mode verdict.
            if exc.status == 409 and "already open" in exc.detail:
                return True
            _session_serve_failed(f"could not record the task start on the session's serve: {exc}", cfg)
            return False
        except ServeUnreachable as exc:
            # A serve that answered health() on the reuse path can still
            # refuse the record while its request handler comes up. Retry
            # against the readiness budget -- a write that ends in the
            # same state when retried, not a failure the first blip
            # becomes. The session lock is held, so a concurrent start
            # cannot double-spawn while this hook waits.
            if time.monotonic() >= deadline:
                _session_serve_failed(f"could not record the task start on the session's serve: {exc}", cfg)
                return False
            time.sleep(0.05)
        except ServeError as exc:
            _session_serve_failed(f"could not record the task start on the session's serve: {exc}", cfg)
            return False


def _record_task_start_boundary_for_task(task_id: str, cfg: config_mod.Config) -> Any:
    """Compose the ``task.start`` the serve records for the session's task."""
    from kyvvu_engine import ActionKind

    return make_task_behavior(
        kind=ActionKind.task_start,
        task_id=task_id,
        seq=1,
        agent_id=cfg.agent_id or "",
    )


# ---------------------------------------------------------------------------
# Hook handlers
# ---------------------------------------------------------------------------


def _end_session_serve(session_id: str, root: Path, *, task_id: str | None, agent_id: str) -> None:
    if serve_hooks.resident_client is not None:
        if task_id is not None:
            serve_hooks.resident_client.end_task(task_id, agent_id)
        return
    serve_process.stop(session_id, root, task_id=task_id, agent_id=agent_id)


def _close_out_task(
    cfg: config_mod.Config,
    session_id: str,
    task_id: str,
    claim: Path | None,
    log_file: Path | None = None,
    *,
    reason: str = "session_end",
    config_dir: Path | None = None,
) -> None:
    """End *task_id* on the session's serve, then discard the claimed state.

    Both ways a task can end -- ``SessionEnd`` and the rotation behind
    ``/clear`` -- come through here, because they were previously two code
    paths and only one of them ended the task: ``rotate_session`` returned
    the outgoing state and its caller dropped it, so a ``/clear`` left an
    orphan ``task.start`` server-side with no terminator (#416). Sharing the
    path is what stops them drifting apart again.

    The engine owns the history and its export, so the whole close is one
    ``end_task``: the serve settles the task's record, stamps the provenance,
    exports, and is stopped (``serve_process.stop`` reaps the process whether
    or not the call took). The claimed state holds no steps, so nothing of
    the task's trail is discarded with it: *claim* is the
    exclusive-ownership marker (:func:`~kyvvu_claude.session.claim_session`,
    :func:`~kyvvu_claude.session.rotate_session_txn`), unlinked once the end
    has been asked of the serve.

    Never raises. A serve that will not take the end is the session-died case
    the design covers with ``--idle-exit``; the failure is logged, and the
    claim is still discarded -- keeping it would only re-end a task the
    engine already settled.

    Args:
        cfg: Current configuration.
        session_id: The Claude Code session whose serve the task is on.
        task_id: The task to end.
        claim: The claimed state file to discard, or ``None``.
        log_file: Override for the session log file.
        reason: Why the task ended, for the session log.
        config_dir: Override for the config directory.
    """
    try:
        _end_session_serve(
            session_id,
            config_dir or config_mod.CONFIG_DIR,
            task_id=task_id,
            agent_id=cfg.agent_id or "",
        )
        session_log.log_session_event("task_end", f"task_id={task_id}", log_file)
    except Exception as exc:  # noqa: BLE001 -- must never break the session
        print(
            f"kyvvu: could not end task {task_id} on the session's serve ({type(exc).__name__}: {exc}).",
            file=sys.stderr,
        )
        try:
            session_log.log_session_event("task_end_failed", f"task_id={task_id} ({type(exc).__name__})", log_file)
        except Exception:  # noqa: BLE001, S110 - best effort operation must not affect the primary result
            pass
    if claim is not None:
        try:
            claim.unlink()
        except OSError:
            pass


def handle_session_start(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``SessionStart`` hook event.

    Creates or resumes a session, refreshes policies, starts the session's
    ``kyvvu-serve``, opens its task on it, and cleans up old session files.
    A new task (``startup``, ``clear``, or a resume with no session to
    resume) is opened on the serve before its session file is published, so
    a session file always names a task the serve has open; resuming a session
    whose task is already open (``resume``, ``compact``) reuses the serve and
    opens nothing.

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Hook response dict with ``additionalContext``.
    """
    cfg = config_mod.load(config_dir)
    if not cfg.is_initialized:
        print("[kyvvu] Not initialized — run 'kyvvu-claude setup' first", file=sys.stderr)
        return {}

    root = config_dir or config_mod.CONFIG_DIR
    session_id = event.get("session_id", "unknown")
    # Repairing the tree refuses a socket it does not know -- the retired
    # resident sidecar's, left behind by an earlier release -- and the refusal
    # must not cost the session its start; the session's own serve files are
    # made privately at spawn regardless.
    if session_mod.valid_session_id(session_id):
        try:
            secure_tree(root, sidecar_socket=root / config_mod.SIDECAR_SOCKET_NAME)
        except OSError as exc:
            print(f"[kyvvu] could not repair the private state tree: {exc}", file=sys.stderr)
    source = event.get("source", "startup")

    # A process per hook fetches before publishing a task, so its start policy
    # sees the current set. Through the boundary: a bad cache becomes a
    # reported unavailable state, not an exception that handle_hook would turn
    # into an allow. Only the platform is fetched from: ``--local`` names a
    # manifest (finding 17).
    #
    # SessionStart is the one hook that fetches, so it names the session's
    # metering instance; every other hook reads the disk cache and builds a
    # runner with no session id (#8i4.13 / a3412579). The fetch also refreshes
    # the shared on-disk cache the serve reads its policies from, so the
    # engine this session's hooks govern through sees the same set.
    runner = resident_runner if resident_runner is not None else evaluation.build_runner(
        cfg, config_dir, session_id=event.get("session_id"),
    )
    fetched = resident_runner is None and runner.settings.policy_source_kind() is PolicySourceKind.api
    outcome = (
        policy_state.enforcing(runner.policy_status()) if resident_runner is not None
        else _policy_outcome(runner, config_dir, agent_id=cfg.agent_id, fetch_from_api=fetched)
    )

    if cfg.api_key and outcome is not None and outcome.state is PolicyLoadState.unavailable:
        _report_policy_state(outcome, log_file)
        return {
            "continue": False,
            "stopReason": "[kyvvu] Platform policies unavailable and no usable cache; session cannot start.",
        }

    # The session's one serve starts with the session lock released, before
    # the rotate transaction below: taking the lock first and then spawning
    # would hold every hook of the session queued behind the spawn and its
    # readiness wait. The spawn is idempotent across concurrent SessionStarts
    # (its claim marker makes them exactly one process), so two starters that
    # both pass this point share the one serve.
    serve_client: ServeClient | None = None
    serve_refusal: _SessionStartRefused | None = None
    ungoverned_reason: str | None = None
    try:
        serve_client = _start_session_serve(session_id, cfg, config_dir)
        if resident_runner is not None:
            outcome = policy_state.enforcing(serve_client.health())
    except _SessionStartRefused as refused:
        # fail_mode decides, as it does for a tool call the serve cannot
        # govern: ``closed`` refuses the session; ``open`` lets it start
        # ungoverned. Under ``open`` the failure is reported to stderr AND
        # named in the banner: a session without its serve has no engine
        # history, and a banner that still says "Compliance monitoring
        # active" would claim a governance the hook knows it does not have.
        if cfg.fail_mode == "closed":
            serve_refusal = refused
        else:
            ungoverned_reason = str(refused)
            print(f"[kyvvu] {refused}", file=sys.stderr)

    # /clear normally arrives as SessionEnd(reason="clear") followed by
    # SessionStart(source="clear"), and the SessionEnd handler ends the
    # outgoing task on the serve before this runs. This branch's rotation is
    # the fallback for when it did not: the SessionEnd hook was not
    # installed, timed out, or crashed (#416), and the outgoing task is
    # ended here instead -- after the replacement is published, so the
    # session never stands without a task, and outside the session lock, so
    # no network wait is held across it.
    with session_mod.rotate_session_txn(session_id, config_dir) as (
        previous,
        previous_claim,
        fresh,
    ):
        if source == "clear" or previous is None:
            # Open the fresh task on the serve BEFORE the state is published:
            # the transaction writes the state on clean exit from this block,
            # and a session file must always name a task already open on the
            # serve, so a later tool hook routes at a serve that takes its
            # calls. Opening inside the lock is also what serializes the
            # open against a concurrent SessionStart -- the rest meet the
            # serve's idempotent "already open" 409, which is success.
            if serve_client is not None:
                _record_task_start_on_serve(session_id, serve_client, cfg, config_dir, fresh.task_id)
            task_id = fresh.task_id
            outgoing, outgoing_claim = previous, previous_claim
        else:
            # Resuming a session that already exists (``resume``,
            # ``compact``): a state file naming its task already exists.
            # Publishing *fresh* would tell the serve a new task id it never
            # opened, so the state is left exactly as it was: *fresh* carries
            # the existing task's identity. The serve, though, may not be the
            # one that opened it -- it exits on idle, on reboot, on upgrade,
            # and the resume spawned an empty one -- so the task is opened on
            # it again; the serve that still has it answers the idempotent
            # "already open" 409, which is success.
            if serve_client is not None:
                _record_task_start_on_serve(session_id, serve_client, cfg, config_dir, previous.task_id)
            fresh.task_id = previous.task_id
            fresh.created_at_ns = previous.created_at_ns
            fresh.started_at = previous.started_at
            fresh.last_activity_at = previous.last_activity_at
            fresh.transcript_cursors = dict(previous.transcript_cursors)
            fresh.verdicts = dict(previous.verdicts)
            fresh.pending_gates = dict(previous.pending_gates)
            fresh.policy_cache_untrusted = previous.policy_cache_untrusted
            fresh.subagent_links = dict(previous.subagent_links)
            fresh.pending_spawn_steps = list(previous.pending_spawn_steps)
            fresh.pending_spawn_by_tag = dict(previous.pending_spawn_by_tag)
            fresh.last_spawn_step = previous.last_spawn_step
            task_id = fresh.task_id
            outgoing, outgoing_claim = None, None
            if previous_claim is not None:
                previous_claim.unlink()

    reset_from_task_id = outgoing.task_id if outgoing is not None else None
    if outgoing is not None:
        _close_out_task(
            cfg,
            session_id,
            outgoing.task_id,
            outgoing_claim,
            log_file,
            reason="clear",
            config_dir=config_dir,
        )

    # What this session learned about the cache has to reach the cache-only
    # PreToolUse processes that follow it, because they cannot find out for
    # themselves. Persisted in session state rather than in the cache file --
    # the case worth carrying is precisely the one where the cache file could
    # not be written.
    #
    # Not for a refusal as too old (#820). That cause is only diagnosed from
    # a cache that DID record it (an unrecorded one diagnoses as
    # no_usable_cache), so the file describes reality; marking it untrusted
    # made every PreToolUse deny with the "no cache recording a successful
    # fetch" reason instead of the upgrade, while deciding exactly the same.
    # Nor for a set served for another agent (#853): the cache records whose
    # set it is, and the hooks that follow must name that, not a missing cache.
    # Nor when nothing was fetched here: a cache read teaches the session
    # nothing that the hooks after it do not diagnose for themselves.
    from kyvvu_claude.policy_state import UnavailableCause

    if (
        fetched
        and outcome is not None
        and outcome.cause
        not in (
            None,
            UnavailableCause.client_upgrade_required,
            UnavailableCause.agent_mismatch,
        )
    ):
        _mark_cache_untrusted(session_id, config_dir)

    # Cleanup stale sessions
    session_mod.cleanup_stale_sessions(max_age_seconds=86400, config_dir=config_dir)

    # Session log
    session_log.rotate(log_file)
    mode = "enforce" if cfg.enforce else "monitor"
    session_log.log_session_event(
        "task_start",
        f"task_id={task_id}",
        log_file,
    )
    # Must come AFTER rotate(): written before it, the line lands in the log
    # rotate() truncates.
    if reset_from_task_id is not None:
        session_log.log_session_event(
            "task_reset",
            f"previous_task_id={reset_from_task_id} reason={source}",
            log_file,
        )

    # Must come AFTER rotate(): reporting before it would write the notice
    # into the log that rotate() then truncates.
    _report_policy_state(outcome, log_file)

    if serve_refusal is not None:
        return {"continue": False, "stopReason": f"[kyvvu] {serve_refusal}"}

    return {
        "hookSpecificOutput": {
            "hookEventName": "SessionStart",
            "additionalContext": _session_banner(
                outcome,
                task_id=task_id,
                mode=mode,
                enforce=cfg.enforce,
                ungoverned_reason=ungoverned_reason,
            ),
        }
    }


def handle_pre_tool_use(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``PreToolUse`` hook event.

    Evaluates policies against the intended tool call. Returns a deny decision
    if a policy blocks and enforce mode is active.

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Hook response dict — empty for allow, ``permissionDecision: "deny"``
        for block.
    """
    cfg = config_mod.load(config_dir)
    if not cfg.is_initialized:
        # No agent_id: there is no agent to evaluate for, and nothing is ever
        # evaluated under an empty one (#853). A config that asks to enforce
        # is refused, as an unusable policy set is.
        if cfg.enforce or cfg.fail_mode == "closed":
            return _failure_deny(
                "kyvvu-claude is not initialized (its config names no agent_id); run 'kyvvu-claude setup'."
            )
        return {}

    from kyvvu_claude import native_approval

    session_id: str = event.get("session_id", "unknown")
    if serve_hooks.resident_client is not None or _served_session_active(session_id, config_dir):
        return _serve_pre_tool_use(event, cfg, session_id, config_dir, log_file)
    conflicts = native_approval.input_conflicts(event) if cfg.enforce else []
    if conflicts:
        return _failure_deny(native_approval.input_denial_reason(conflicts))
    return _headless_pre_tool_use(cfg, event, config_dir, log_file)


def handle_post_tool_use(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``PostToolUse`` hook event.

    Records the completed tool call in session history for path-dependent
    policy evaluation in future PreToolUse calls.

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Empty dict (PostToolUse never blocks).
    """
    cfg = config_mod.load(config_dir)
    if not cfg.is_initialized:
        return {}

    session_id: str = event.get("session_id", "unknown")
    if _served_session_active(session_id, config_dir):
        # The session's serve owns the record (#1043/#1044): the completion
        # settles the intent its PreToolUse registered, and the engine stamps
        # the export's provenance. A serve that cannot take it is a governance
        # failure worth logging -- PostToolUse never blocks, so the verdict is
        # the empty one either way.
        return _serve_post_tool_use(event, cfg, session_id, config_dir, log_file)

    # No serve was ever started for this session: nothing to record on, and
    # PostToolUse never blocks.
    return {}


def handle_subagent_start(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``SubagentStart`` hook event.

    Establishes the parent->child back-reference for sub-agent steps (issue #237).

    Payload note (confirmed against the Claude Code hooks reference):
    ``SubagentStart`` carries ``session_id`` (the parent's), ``transcript_path``
    (the parent's, NOT the sub-agent's), ``cwd``, ``permission_mode``,
    ``agent_id`` (the sub-agent's id/type, e.g. ``"Explore"``), and
    ``agent_type``. It does NOT carry the spawning parent ``Agent``/``Task``
    step number or the sub-agent's own transcript path. So we link by recency:
    queue the most-recent parent spawn step; the first inner step that surfaces
    a new sub-agent tag claims it (see :meth:`SessionState.link_spawn`).

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Empty dict.
    """
    cfg = config_mod.load(config_dir)
    if not cfg.is_initialized:
        return {}

    session_id: str = event.get("session_id", "unknown")
    agent_id_val: str = str(event.get("agent_id", ""))
    if _served_session_active(session_id, config_dir):
        # The spawn link is a column of the session's state, not engine
        # history: the serve owns the history and knows no spawn linkage, so
        # the hook keeps the link itself; nothing here calls the serve
        # (#1043/#1044).
        serve_hooks.serve_subagent_start(event, cfg, session_id, config_dir)
    session_log.log_session_event("subagent_start", f"agent={agent_id_val}", log_file)
    return {}


def handle_subagent_stop(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``SubagentStop`` hook event.

    A shared-memory sub-agent remains within its parent's task, so stopping it
    does not add a task boundary. The lifecycle event is logged separately.

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Empty dict.
    """
    cfg = config_mod.load(config_dir)
    if not cfg.is_initialized:
        return {}

    agent_id_val: str = str(event.get("agent_id", ""))
    session_log.log_session_event("subagent_stop", f"agent={agent_id_val}", log_file)
    return {}


def handle_session_end(
    event: dict[str, Any],
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Handle a ``SessionEnd`` hook event.

    Records the task's ``task.end`` boundary on the session's serve, ends the
    task there -- which flushes its buffered steps to the configured sink --
    stops the serve, and ends the session.

    Args:
        event: The hook event dict from Claude Code.
        config_dir: Override for the config directory.
        log_file: Override for the session log file.

    Returns:
        Empty dict.
    """
    cfg = config_mod.load(config_dir)
    session_id: str = event.get("session_id", "unknown")

    # Take the instant we were told to end a task, BEFORE doing anything that
    # can block. A /clear rotating in a replacement while this handler is
    # still working must not result in the replacement being ended instead.
    started_ns = time.time_ns()
    ending_task_id = (
        state.task_id
        if (state := session_mod.load_session(session_id, config_dir)) is not None and state.created_at_ns <= started_ns
        else None
    )

    # One serve per session (#1044): SessionEnd ends its task on it and stops
    # the process, BEFORE the state is claimed. The engine owns the history
    # and its export, so ending on the serve is the whole close; the claim
    # afterwards is only the exclusion that makes exactly one closer. A serve
    # that never started is not an error, and a failure to stop one is not a
    # hook failure.
    #
    # The boundary is recorded first: ``end_task`` only settles and exports
    # what was recorded, and a task whose last write it is exports with no
    # ``task.end`` -- the trace the SDK's own close produces, unterminated.
    # ``/record`` takes the boundary even on a closing task, so recording it
    # ahead of the end is never refused. A failure here is best-effort: the
    # stop below still settles and exports the task, and the serve never
    # blocks on the hook it is stopping for.
    if ending_task_id is not None:
        try:
            from kyvvu_engine import ActionKind

            serve_hooks._session_client(session_id, cfg, config_dir).record(
                make_task_behavior(
                    kind=ActionKind.task_end,
                    task_id=ending_task_id,
                    seq=0,  # the engine assigns the record's place in the task
                    agent_id=cfg.agent_id or "",
                ),
                timeout=2.0,
            )
        except Exception as exc:  # noqa: BLE001 - the close below must still run
            print(f"[kyvvu] could not record the session's task end on its serve: {exc}", file=sys.stderr)
    try:
        _end_session_serve(
            session_id,
            config_dir or config_mod.CONFIG_DIR,
            task_id=ending_task_id,
            agent_id=cfg.agent_id or "",
        )
    except Exception as exc:  # noqa: BLE001 - reaping must not fail the hook
        print(f"[kyvvu] could not stop the session's serve: {exc}", file=sys.stderr)

    # Claim the state -- read and remove in one locked step -- so a concurrent
    # /clear rotation finds no state and does not end the task a second time.
    if ending_task_id is not None:
        claimed = session_mod.claim_session(session_id, config_dir, max_created_ns=started_ns)
        if claimed is not None:
            _state, claim_path = claimed
            if claim_path is not None:
                try:
                    claim_path.unlink()
                except OSError:
                    pass
    session_log.log_session_event("task_end", f"task_id={ending_task_id}", log_file)
    return {}


# ---------------------------------------------------------------------------
# Main dispatch
# ---------------------------------------------------------------------------


def handle_hook(
    stdin_data: str | bytes | None = None,
    config_dir: Path | None = None,
    log_file: Path | None = None,
) -> dict[str, Any]:
    """Read hook event from stdin, dispatch, write response to stdout.

    This is the main entry point called by the ``kyvvu-claude hook`` CLI
    command. PreToolUse exceptions deny in closed mode; other exceptions
    return ``{}``.

    Args:
        stdin_data: Override stdin input (used in tests).
        config_dir: Override for the config directory (used in tests).
        log_file: Override for the session log file (used in tests).

    Returns:
        The hook response dict.
    """
    hook_name: str = ""
    event: dict[str, Any] = {}
    try:
        raw = stdin_data if stdin_data is not None else sys.stdin.read()
        event = json.loads(raw)
        hook_name = event.get("hook_event_name", "")

        if hook_name in {
            "PreToolUse",
            "PostToolUse",
            "PostToolUseFailure",
            "SessionStart",
            "SessionEnd",
            "SubagentStart",
            "SubagentStop",
        } and not session_mod.valid_session_id(event.get("session_id", "unknown")):
            print("[kyvvu] Rejected invalid session_id", file=sys.stderr)
            if hook_name == "PreToolUse":
                cfg = config_mod.load(config_dir)
                if cfg.enforce or cfg.fail_mode == "closed":
                    return _failure_deny("invalid session_id.")
            return {}

        if hook_name == "PreToolUse":
            result = handle_pre_tool_use(event, config_dir, log_file)
        elif hook_name in {"PostToolUse", "PostToolUseFailure"}:
            result = handle_post_tool_use(event, config_dir, log_file)
        elif hook_name == "SessionStart":
            result = handle_session_start(event, config_dir, log_file)
        elif hook_name == "SessionEnd":
            result = handle_session_end(event, config_dir, log_file)
        elif hook_name == "SubagentStart":
            result = handle_subagent_start(event, config_dir, log_file)
        elif hook_name == "SubagentStop":
            result = handle_subagent_stop(event, config_dir, log_file)
        else:
            result = {}

        return result

    except MappingError as exc:
        print(f"[kyvvu] mapping failed: {exc}", file=sys.stderr)
        if hook_name == "PreToolUse":
            return _failure_deny("template mapping failed.")
        return {}
    except config_mod.ConfigLoadError as exc:
        print(f"[kyvvu] {exc}", file=sys.stderr)
        if hook_name == "PreToolUse":
            return _failure_deny("configuration cannot be read or validated.")
        return {}
    except Exception as exc:
        traceback.print_exc(file=sys.stderr)
        if hook_name == "PreToolUse":
            try:
                if config_mod.load(config_dir).fail_mode == "closed":
                    return _failure_deny(f"hook failed ({type(exc).__name__}: {exc}).")
            except Exception:  # noqa: S110 - best effort operation must not affect the primary result
                pass  # The configured mode could not be read; retain the default open verdict.
        return {}
