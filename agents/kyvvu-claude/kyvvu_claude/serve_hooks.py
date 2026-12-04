"""Map Claude events and govern them with the session's resident engine.

The kyvvu-serve event extension binds a local client to the sole runner. The
console hooks forward unchanged events and never import these handlers. The
server owns task identity, transcript cursors, spawn links, delivered verdicts
and pending native approvals; the engine owns history and export.

The socket-client path also supports offline callers exercising these handlers
against an existing serve. Failures are mapped once by the caller's fail_mode.
"""

from __future__ import annotations

import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

from kyvvu_engine import Action, Behavior, EvalContext, PolicyResult, capture_step_name, compliant_action_id
from kyvvu_engine import agent_decision

from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation, native_approval
from kyvvu_claude import serve_process
from kyvvu_claude import session as session_mod
from kyvvu_claude.agent import declared_tools
from kyvvu_templates import limits
from kyvvu_templates.limits import MappingError

from kyvvu_claude.mapper import make_llm_call_behavior, map_tool_to_behavior
from kyvvu_claude import subagent as subagent_mod
from kyvvu_claude.serve_client import ServeClient, ServeError, ServeRejected, ServeUnreachable
from kyvvu_claude.transcript import read_new_llm_calls

# Bound only by the event extension inside kyvvu-serve; hooks never set this.
resident_client: ServeClient | None = None

# Serialise one session's calls on its serve across the threads of one hook
# process (the resident sidecar's composition calls the handlers in threads):
# a transcript model call must be recorded before the PreToolUse that follows
# it is evaluated, and two completions must settle in one order. Hook
# *processes* serialise on the session lock instead; this is the same
# critical section, without the on-disk state file, for a process that never
# writes one.
_SERVE_CALL_LOCKS: dict[str, threading.Lock] = {}
_SERVE_CALL_LOCKS_GUARD = threading.Lock()
_SERVE_CALL_LOCKS_LIMIT = 64


def _serve_call_lock(session_id: str) -> threading.Lock:
    """Return the per-session serve-call lock for this process."""
    with _SERVE_CALL_LOCKS_GUARD:
        lock = _SERVE_CALL_LOCKS.get(session_id)
        if lock is None:
            while len(_SERVE_CALL_LOCKS) >= _SERVE_CALL_LOCKS_LIMIT:
                _SERVE_CALL_LOCKS.pop(next(iter(_SERVE_CALL_LOCKS)))
            lock = threading.Lock()
            _SERVE_CALL_LOCKS[session_id] = lock
        return lock


def clear_serve_call_locks() -> None:
    """Release the per-session locks (a stopped resident app, or a test)."""
    with _SERVE_CALL_LOCKS_GUARD:
        _SERVE_CALL_LOCKS.clear()


class ServeGovernanceFailed(RuntimeError):
    """The session's serve could not apply the session's governance.

    Carries the reason the ``fail_mode`` verdict is built from: the serve's
    log is named, so the refusal says where the failure is diagnosed. This
    never escapes a handler -- each maps it to the verdict -- so it is
    raised, rather than returned, only so the several call sites share one
    mapping at the handler's boundary.
    """


@dataclass(frozen=True)
class _ServedSession:
    """Where this session's governance lives: its serve and its task id."""

    client: ServeClient
    task_id: str


def _adopting(session_id: str, root: Path) -> bool:
    """Whether the session was started by a previous kyvvu-claude version.

    This version's SessionStart leaves the serve token before anything else
    (``serve_process._sweep_for_spawn``), and a serve that later dies leaves
    it too; only a session started before serves existed has none.
    """
    return not serve_process._paths(root, session_id).token.exists()


def _session_client(
    session_id: str, cfg: config_mod.Config, config_dir: Path | None
) -> ServeClient:
    """A client for the session's live serve, or raise :class:`ServeGovernanceFailed`.

    A hook never spawns: spawning is SessionStart's, and a tool hook that
    arrived before any SessionStart, or after its serve died, would otherwise
    start a serve nothing ever ends on the session's behalf. Reuse only --
    ``serve_process.reuse`` takes a live one and refuses otherwise. The one
    exception is *adopting*: a session a previous kyvvu-claude version
    started has no serve of this version's, and ``ensure_started`` starts
    one to open its recorded task. A refusal, like an unreachable one, is
    the caller's fail_mode verdict.
    """
    if resident_client is not None:
        return resident_client
    root = config_dir or config_mod.CONFIG_DIR
    try:
        if _adopting(session_id, root):
            return serve_process.ensure_started(session_id, cfg, root)
        return serve_process.reuse(session_id, root)
    except serve_process.StartRefused as exc:
        raise ServeGovernanceFailed(str(exc)) from exc


def _serve_log_hint(session_id: str, config_dir: Path | None) -> str:
    """The path of the session's serve log, for the fail_mode verdict's reason."""
    root = config_dir or config_mod.CONFIG_DIR
    return str(serve_process._paths(root, session_id).log)


def _served_session(
    session_id: str, cfg: config_mod.Config, config_dir: Path | None, event: dict[str, Any]
) -> _ServedSession:
    """The session's serve and task, learned from what its SessionStart recorded.

    A tool hook opens nothing: a session whose state names no task was never
    started through SessionStart (the hooks were installed mid-session), and
    its serve -- when one answers -- has no task open either, so its
    ``/evaluate`` would only 409. Both are the same governance failure, and
    the state read teaches the hook the task id without writing any session
    state of its own.

    A session whose task was recorded with no serve token beside it was
    started by a previous kyvvu-claude version, whose serve -- if it had one
    -- never opened the task on this version's: the serve started here adopts
    the session by opening its recorded task, so the call is governed and
    exported rather than refused. A serve that dies after this version started
    it leaves its token, and stays the fail_mode verdict.
    """
    root = config_dir or config_mod.CONFIG_DIR
    adopting = _adopting(session_id, root)
    client = _session_client(session_id, cfg, config_dir)
    state = session_mod.load_session(session_id, config_dir)
    task_id = state.task_id if state is not None else ""
    if not task_id:
        raise ServeGovernanceFailed(
            "the session has no recorded task (it never went through "
            "SessionStart); its kyvvu-serve cannot govern it"
        )
    served = _ServedSession(client, task_id)
    if adopting:
        try:
            _reprime_task(served, cfg, event)
        except ServeError as exc:
            raise _governance_failure(exc, session_id, config_dir) from exc
    return served


def _governance_failure(exc: BaseException, session_id: str, config_dir: Path | None) -> ServeGovernanceFailed:
    """Name a serve call's failure for the verdict, with the serve log.

    A 4xx rejection the one re-prime did not fix means the hook and its serve
    disagree about the session in a way the task record cannot settle (a
    task state the serve does not have, a duplicate it already took): nothing
    further is replayed, and the disagreement is the fail_mode verdict, as
    the design decides -- the same refusal a wedged in-process runner used to
    be, rather than a retry that would only double the record.
    """
    log = _serve_log_hint(session_id, config_dir)
    return ServeGovernanceFailed(
        f"the session's kyvvu-serve did not take the call "
        f"({type(exc).__name__}: {exc}); see {log}"
    )


def _reprime_task(served: _ServedSession, cfg: config_mod.Config, event: dict[str, Any]) -> None:
    """Re-open the session's task on a serve that lost it, once.

    A respawned serve starts with an empty engine: its ``/evaluate`` of an
    open session's first step would 409 for a task it never opened, and the
    session's every later call would be the fail_mode verdict even though a
    healthy serve answers. SessionStart's record of the task is the one fact
    that re-arms it, so a refused call re-records ``task.start`` exactly as
    SessionStart recorded it -- the idempotent "already open" 409 is success
    too. A serve that refuses the re-prime any other way is not empty; it
    keeps its disagreement, and the refused call is not replayed into it.
    """
    from kyvvu_claude import session_handlers as hooks  # deferred: hooks imports this module

    behavior = hooks._record_task_start_boundary_for_task(served.task_id, cfg)
    context = _serve_context(cfg, served.task_id, event)
    try:
        served.client.record(behavior, context, timeout=5.0)
    except ServeRejected as exc:
        if exc.status == 409 and "already open" in exc.detail:
            return  # the serve never lost the task; the refusal is the verdict
        raise


def _delivered_verdict(
    session_id: str, tool_use_id: str, config_dir: Path | None
) -> dict[str, Any] | None:
    """The verdict an earlier delivery of this PreToolUse got, if any."""
    if not tool_use_id:
        return None
    state = session_mod.load_session(session_id, config_dir)
    if state is None:
        return None
    return state.verdicts.get(tool_use_id)


def _note_verdict(
    session_id: str, task_id: str, tool_use_id: str, verdict: dict[str, Any], config_dir: Path | None
) -> None:
    """Remember *verdict* for a redelivery of this PreToolUse."""
    try:
        with session_mod.mutate_session(session_id, config_dir, create_if_missing=False) as state:
            if state.task_id == task_id:
                state.note_verdict(tool_use_id, verdict)
    except Exception as exc:  # noqa: BLE001 - bookkeeping must not replace a decided verdict
        print(f"[kyvvu] could not cache the tool verdict: {exc}", file=sys.stderr)


def _settle_verdict(session_id: str, tool_use_id: str, config_dir: Path | None) -> None:
    """Forget a completed call's verdict: no PreToolUse follows its PostToolUse."""
    try:
        with session_mod.mutate_session(session_id, config_dir, create_if_missing=False) as state:
            state.verdicts.pop(tool_use_id, None)
    except FileNotFoundError:
        return


def _record_transcript_calls(
    served: _ServedSession,
    session_id: str,
    cfg: config_mod.Config,
    transcript_path: str,
    config_dir: Path | None,
) -> None:
    """Record the transcript's new model calls on the serve, in transcript order.

    A model call is recorded *before* the PreToolUse it precedes is
    evaluated, so a path rule (``conditional_successor_required``,
    ``tainted_path_block``) sees the call when it judges the tool. The cursor
    is the hook's only persisted per-session state for this, and it advances
    only once every call read has been recorded: a hook that fails mid-way
    leaves the cursor behind, and the next hook re-reads -- the serve's
    ``action_id`` uniqueness (the id derives from the transcript entry's
    ``uuid``) makes a re-record of a call already taken a no-op rather than a
    duplicate, so the retry ends in the same state.
    """
    while True:
        state = session_mod.load_session(session_id, config_dir)
        cursor = state.cursor_for(transcript_path) if state is not None else 0
        llm_calls, new_line_count = read_new_llm_calls(transcript_path, cursor)
        for llm_call in llm_calls:
            try:
                behavior = make_llm_call_behavior(
                    llm_call=llm_call,
                    task_id=served.task_id,
                    seq=0,  # the engine assigns the record's place in the task
                    agent_id=cfg.agent_id or "",
                )
            except Exception as exc:  # noqa: BLE001 -- must never wedge the session
                # One malformed transcript entry must not repeat on every
                # later hook: skip it, as the in-process path does.
                print(
                    f"kyvvu: skipped an unrecordable transcript LLM call ({type(exc).__name__}: {exc})",
                    file=sys.stderr,
                )
                continue
            try:
                served.client.record(behavior, timeout=5.0)
            except ServeRejected as exc:
                if exc.status == 422:
                    # This call is already recorded (a retry, a cursor that
                    # slipped, a transcript that repeats earlier entries):
                    # record it once, and this is that once.
                    continue
                raise _governance_failure(exc, session_id, config_dir) from exc
            except ServeError as exc:
                raise _governance_failure(exc, session_id, config_dir) from exc
        with session_mod.mutate_session(session_id, config_dir) as current:
            if current.task_id != served.task_id:
                raise ServeGovernanceFailed(
                    "the session's task changed while the transcript was being "
                    "recorded; the serve governs one task per session"
                )
            if current.cursor_for(transcript_path) == cursor:
                current.set_cursor(transcript_path, new_line_count)
                return
        # A concurrent hook advanced the cursor past these lines: re-read
        # from there rather than trust a stale snapshot.


def _serve_context(cfg: config_mod.Config, task_id: str, event: dict[str, Any]) -> EvalContext:
    """The ``EvalContext`` of one serve call, from the event's own fields."""
    from kyvvu_claude import session_handlers as hooks  # deferred: hooks imports this module

    return EvalContext(
        agent_id=cfg.agent_id or "",
        task_id=task_id,
        environment=cfg.environment,
        risk_classification=cfg.risk_classification,
        # The allowlist policy fails closed on an empty list, so without this
        # every resource, exec and credential call is denied.
        agent_allowed_tools=declared_tools(cfg),
        project_root=hooks._project_root(event),
    )


def _map_call(
    cfg: config_mod.Config,
    task_id: str,
    tool_name: str,
    tool_input: dict[str, Any],
    tool_use_id: str,
) -> Any:
    """Map the tool call to its intent behaviour, stamped with the attempt's id.

    The ``tool_use_id`` is the attempt's identity: unique within the task, so
    a PreToolUse delivered again for an in-flight call is the same attempt
    (the serve's ``action_id`` handling answers the duplicate), and a
    ``/record`` pairs with its ``/evaluate`` through it.
    """
    behavior = map_tool_to_behavior(
        tool_name=tool_name,
        tool_input=tool_input,
        task_id=task_id,
        seq=0,  # the engine assigns the record's place in the task
        agent_id=cfg.agent_id or "",
        template_path=cfg.template_file.strip() or None,
    )
    call_id = tool_use_id or uuid4().hex
    return behavior.model_copy(update={
        "action_id": compliant_action_id(call_id),
        "properties": {**behavior.properties, "call_id": call_id},
    })


def _stamp_subagent(behavior: Any, session_id: str, transcript_path: Any, config_dir: Path | None) -> Any:
    """Stamp a serve-routed step with its sub-agent correlation tag.

    The serve owns history and knows no spawn linkage, so the in-process path
    never had to give it one: the ``kyvvu.subagent`` property (the correlation
    tag, nesting depth, and the parent ``Agent``/``Task`` step that spawned a
    sub-agent) is added here from the hook's ``transcript_path`` and the
    session's spawn-link column, exactly as the in-process path stamped it
    (:func:`kyvvu_claude.subagent.stamp`). The spawn link is what the exported
    trace uses to show a sub-agent step as the child of its spawning step.

    A step whose session state is unreadable keeps no tag: the stamp is
    correlation metadata, not governance, so a missing one never fails a call.
    """
    if not isinstance(transcript_path, str) or not subagent_mod.is_subagent(transcript_path):
        return behavior
    tag = subagent_mod.subagent_tag(transcript_path)
    try:
        with session_mod.mutate_session(session_id, config_dir) as state:
            spawn_seq = state.link_spawn(tag)
    except FileNotFoundError:
        spawn_seq = None
    dumped = behavior.model_dump(mode="json")
    subagent_mod.stamp(dumped, tag=tag, depth=1, spawn_seq=spawn_seq)
    return type(behavior).model_validate(dumped)


def _note_parent_spawn(
    session_id: str, tool_name: str, transcript_path: Any, settled_seq: int, config_dir: Path | None
) -> None:
    """Remember a completed parent ``Agent``/``Task`` step as the pending spawn.

    A parent-level ``Agent``/``Task`` tool call spawns a sub-agent. The engine
    assigns the settled step its sequence (the ``/record`` answer), and that
    step number is the spawn the matching ``SubagentStart`` queues
    (:meth:`~kyvvu_claude.session.SessionState.note_spawn`) and the child's
    first inner step claims (:meth:`~.SessionState.link_spawn`) for the
    parent->child back-reference. The in-process path set the same column
    (``last_spawn_step``); the serve path learns the sequence from the serve's
    record answer instead of a local step counter.
    """
    from kyvvu_claude import session_handlers as hooks_mod  # deferred: session_handlers as hooks imports this module

    if tool_name not in hooks_mod._SPAWN_TOOLS:
        return
    if subagent_mod.is_subagent(transcript_path if isinstance(transcript_path, str) else None):
        return
    try:
        with session_mod.mutate_session(session_id, config_dir) as state:
            state.last_spawn_step = settled_seq
    except FileNotFoundError:
        return


def _input_denial(
    served: _ServedSession, event: dict[str, Any], cfg: config_mod.Config, config_dir: Path | None,
    behavior: Behavior, reason: str, conflicts: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Return the refusal even if retaining it for recovery fails."""
    verdict = {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "[kyvvu] " + reason,
    }}
    try:
        served.client.record(behavior.model_copy(update={
            "action_id": str(uuid4()), "output": {"status": "blocked", "error": reason},
            "properties": {**behavior.properties, "input_unverifiable": True,
                           **({"conflicting_hooks": conflicts} if conflicts is not None else {})},
        }), _serve_context(cfg, served.task_id, event))
    except Exception as exc:  # noqa: BLE001 - recording must not replace an input denial
        print(f"[kyvvu] could not record the input denial: {exc}", file=sys.stderr)
    if event.get("tool_use_id"):
        _note_verdict(event["session_id"], served.task_id, event["tool_use_id"], verdict, config_dir)
    return verdict


def serve_pre_tool_use(
    event: dict[str, Any],
    cfg: config_mod.Config,
    session_id: str,
    config_dir: Path | None,
    *, log_file: Path | None = None,
) -> dict[str, Any]:
    """Govern one ``PreToolUse`` on the session's serve.

    Returns the hook verdict: ``{}`` for allow, an ``ask`` decision for a
    failed ``high`` under enforce, a deny for a block under enforce. The
    engine records the intent (and, when it blocks under decision D1, the
    blocked step itself, with the provenance); the hook appends nothing to
    any history of its own.

    Raises:
        ServeGovernanceFailed: The serve could not govern the call; the
            caller maps it to the configured ``fail_mode`` verdict.
    """
    tool_name: str = event.get("tool_name", "")
    tool_input: dict[str, Any] = event.get("tool_input", {})
    tool_use_id: str = event.get("tool_use_id") or ""
    transcript_path = event.get("transcript_path")

    with _serve_call_lock(session_id):
        served = _served_session(session_id, cfg, config_dir, event)
        delivered = _delivered_verdict(session_id, tool_use_id, config_dir)
        try:
            # Bound full input before expensive template classification. The
            # hook deadline must not expire before its refusal is retained.
            limits.data_size(tool_input)
        except MappingError as exc:
            from kyvvu_claude.mapper import make_internal_behavior

            behavior = make_internal_behavior(
                "input_denial", served.task_id, 0, cfg.agent_id or "", capture_step_name(tool_name or "tool"),
            ).model_copy(update={"properties": {"call_id": tool_use_id or uuid4().hex}})
            return _input_denial(served, event, cfg, config_dir, behavior, str(exc))
        conflicts = native_approval.input_conflicts(event) if cfg.enforce else []
        if conflicts:
            behavior = _map_call(cfg, served.task_id, tool_name, tool_input, tool_use_id)
            return _input_denial(served, event, cfg, config_dir, behavior,
                                 native_approval.input_denial_reason(conflicts), conflicts)
        if delivered is not None:
            # A redelivery of a PreToolUse already evaluated: the serve took
            # its action_id once, so the call keeps the verdict it got.
            state = session_mod.load_session(session_id, config_dir)
            if state is not None and tool_use_id in state.pending_gates and not native_approval.available(
                event, config_dir or config_mod.CONFIG_DIR
            ):
                delivered = _approval_denial(delivered)
                _note_verdict(session_id, served.task_id, tool_use_id, delivered, config_dir)
            return delivered
        if isinstance(transcript_path, str) and transcript_path:
            _record_transcript_calls(served, session_id, cfg, transcript_path, config_dir)
        behavior = _map_call(cfg, served.task_id, tool_name, tool_input, tool_use_id)
        behavior = _stamp_subagent(behavior, session_id, transcript_path, config_dir)
        context = _serve_context(cfg, served.task_id, event)
        try:
            result = evaluation.evaluate_behavior(served.client, behavior, context, timeout=10.0)
        except MappingError as exc:
            return _input_denial(served, event, cfg, config_dir, behavior, str(exc))
        except ServeUnreachable:
            # A reused serve that had gone away: its respawned engine is
            # empty. Re-record the session's task and try the call once more.
            try:
                _reprime_task(served, cfg, event)
                result = evaluation.evaluate_behavior(served.client, behavior, context, timeout=10.0)
            except ServeError as exc:
                raise _governance_failure(exc, session_id, config_dir) from exc
        except ServeError as exc:
            raise _governance_failure(exc, session_id, config_dir) from exc
        verdict = _verdict_response(cfg, result, config_dir, event=event, log_file=log_file)
        policies = [PolicyResult.model_validate(entry) for entry in result.policies]
        if cfg.enforce and result.action == "block" and agent_decision(
            Action(result.action), policies, can_show_warning=False
        ) == "ask":
            if not native_approval.available(event, config_dir or config_mod.CONFIG_DIR):
                verdict = _approval_denial(verdict)
                if tool_use_id:
                    _note_verdict(session_id, served.task_id, tool_use_id, verdict, config_dir)
                return verdict
            if not tool_use_id:
                raise ServeGovernanceFailed("an approval requires a tool_use_id")
            gate_result = evaluation.evaluate_behavior(served.client, native_gate(behavior), context)
            if gate_result.action == "block":
                verdict = _verdict_response(cfg, gate_result, config_dir, event=event, log_file=log_file)
                verdict["hookSpecificOutput"]["permissionDecision"] = "deny"
            else:
                with session_mod.mutate_session(session_id, config_dir) as state:
                    state.pending_gates[tool_use_id] = behavior.model_dump(mode="json")
        if tool_use_id:
            _note_verdict(session_id, served.task_id, tool_use_id, verdict, config_dir)
    return verdict


def _approval_denial(verdict: dict[str, Any]) -> dict[str, Any]:
    verdict["hookSpecificOutput"]["permissionDecision"] = "deny"
    verdict["hookSpecificOutput"]["permissionDecisionReason"] = (
        "[kyvvu] Policy needs a human approval that cannot be obtained in this mode or hook configuration."
    )
    return verdict


def native_gate(original: Behavior) -> Behavior:
    """Annotation only: Claude does not provide verified human answers."""
    from kyvvu_claude.mapper import make_internal_behavior

    return make_internal_behavior("native_gate", original.task_id, 0, original.agent_id).model_copy(
        update={"action_id": compliant_action_id(f"{original.action_id}.gate")},
    )


def serve_post_tool_use(
    event: dict[str, Any],
    cfg: config_mod.Config,
    session_id: str,
    config_dir: Path | None,
) -> None:
    """Settle one allowed call on the session's serve: its ``/record``.

    The completed step carries the same ``action_id`` its ``/evaluate``
    registered, so the engine pairs them and stamps the export's
    ``meta["kyvvu.eval"]`` with the preflight's decision. The transcript
    cursor advances too, so the model calls the matching PreToolUse recorded
    are not read a second time here.

    Raises:
        ServeGovernanceFailed: The serve could not take the record. A
            completion only the audit would miss still returns ``{}`` --
            PostToolUse never blocks -- but the failure is raised so the
            caller logs it rather than losing it silently.
    """
    tool_name: str = event.get("tool_name", "")
    tool_input: dict[str, Any] = event.get("tool_input", {})
    tool_output: str | None = event.get("tool_output")
    tool_use_id: str = event.get("tool_use_id") or ""
    transcript_path = event.get("transcript_path")

    with _serve_call_lock(session_id):
        served = _served_session(session_id, cfg, config_dir, event)
        behavior = map_tool_to_behavior(
            tool_name=tool_name,
            tool_input=tool_input,
            task_id=served.task_id,
            seq=0,  # the engine assigns the record's place in the task
            agent_id=cfg.agent_id or "",
            tool_output=tool_output,
            template_path=cfg.template_file.strip() or None,
        )
        # A settled step is one governance outcome the platform audits as an
        # allow: the outcome is recorded (``status: "success"``) alongside the
        # tool's own response, so a ``step.file`` completion -- whose mapper
        # puts the response under ``output.raw`` -- reads as the settled
        # outcome it is. An explicit non-success from the tool is kept.
        output = dict(behavior.output) if isinstance(behavior.output, dict) else {}
        if event.get("hook_event_name") == "PostToolUseFailure":
            output["status"] = "error"
            output["error"] = str(event.get("error", "tool execution failed"))
        else:
            output.setdefault("status", "success")
        behavior = behavior.model_copy(update={"output": output})
        behavior = behavior.model_copy(
            update={"action_id": compliant_action_id(tool_use_id) if tool_use_id else uuid4().hex}
        )
        behavior = _stamp_subagent(behavior, session_id, transcript_path, config_dir)
        try:
            record_result = served.client.record(behavior, timeout=10.0)
        except ServeUnreachable:
            # A reused serve that had gone away: its respawned engine is
            # empty. Re-record the session's task and try the call once more.
            try:
                _reprime_task(served, cfg, event)
                record_result = served.client.record(behavior, timeout=10.0)
            except ServeError as exc:
                raise _governance_failure(exc, session_id, config_dir) from exc
        except ServeError as exc:
            raise _governance_failure(exc, session_id, config_dir) from exc
        if tool_use_id:
            _settle_verdict(session_id, tool_use_id, config_dir)
        _note_parent_spawn(session_id, tool_name, transcript_path, record_result.seq, config_dir)
        # The cursor advances after the record: the model calls the matching
        # PreToolUse recorded are settled history now, and reading them again
        # here would only repeat them. An unreadable session state (no
        # SessionStart ever ran) leaves the cursor where it was; the record
        # above is the step that matters.
        if isinstance(transcript_path, str) and transcript_path:
            _advance_cursor(session_id, served.task_id, transcript_path, config_dir)


def _advance_cursor(
    session_id: str, task_id: str, transcript_path: str, config_dir: Path | None
) -> None:
    """Move the transcript's cursor to its current end, best-effort.

    The model calls before this point were recorded by the matching
    PreToolUse; PostToolUse reads no more of them. A failure is swallowed: the
    next PreToolUse re-reads from the old cursor and the serve's ``action_id``
    uniqueness absorbs the repeat.
    """
    try:
        with session_mod.mutate_session(session_id, config_dir) as state:
            if state.task_id != task_id:
                return
            _, new_line_count = read_new_llm_calls(transcript_path, state.cursor_for(transcript_path))
            state.set_cursor(transcript_path, new_line_count)
    except Exception:  # noqa: BLE001, S110 - the record is taken; the cursor is bookkeeping
        pass


def serve_subagent_start(
    event: dict[str, Any],
    cfg: config_mod.Config,
    session_id: str,
    config_dir: Path | None,
) -> None:
    """Note a sub-agent's spawn link, as the in-process path persists it.

    The serve owns history and knows no spawn linkage: the pending spawn step
    is a column of the session's state the in-process path keeps, so the
    serve path advances the same column the same way, and a later reader of
    the session file sees one shape. Nothing here calls the serve, so nothing
    raises.
    """
    agent_id_val: str = str(event.get("agent_id", ""))
    try:
        with session_mod.mutate_session(session_id, config_dir, create_if_missing=False) as state:
            if state.last_spawn_step is not None:
                state.note_spawn(state.last_spawn_step, agent_id_val)
    except FileNotFoundError:
        return


def _verdict_response(
    cfg: config_mod.Config, result: Any, config_dir: Path | None,
    *, event: dict[str, Any] | None = None, log_file: Path | None = None,
) -> dict[str, Any]:
    """The Claude Code verdict of the serve's typed ``EvaluateResult``.

    The severity-to-decision table is the one the in-process path and
    ``kyvvu-claude report`` share: the serve's policy verdicts are shaped
    exactly as the engine's ``PolicyResult``, so they classify through it
    rather than through a second table that could drift.
    """
    policies = [PolicyResult.model_validate(entry) for entry in result.policies]
    action = Action(result.action)
    verdict = evaluation.classify_pretool_result(
        _ServeEvalResult(action=action, risk_score=result.risk_score, policies=policies),
        enforce=cfg.enforce,
    )
    if verdict.decision == "deny":
        policy_name = verdict.policy_name or "unknown"
        severity = verdict.severity or "unknown"
        if event is not None:
            from kyvvu_claude import session_handlers, session_log

            tool_name = str(event.get("tool_name", ""))
            session_handlers._log_quietly(
                session_log.log_blocked, tool_name, "",
                policy_name, severity, log_file or (config_dir or config_mod.CONFIG_DIR) / "session.log",
            )
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": (
                    f"[kyvvu] Blocked by policy: {policy_name} ({severity}). Risk score: {result.risk_score:.2f}"
                ),
            }
        }
    if verdict.decision == "ask":
        policy_name = verdict.policy_name or "unknown"
        description = evaluation._first_sentence(
            evaluation._policy_descriptions(config_dir).get(policy_name, "")
        )
        reason = f"[kyvvu] {policy_name}"
        if description:
            reason = f"{reason}: {description}"
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "ask",
                "permissionDecisionReason": reason,
            }
        }
    return {}


@dataclass(frozen=True)
class _ServeEvalResult:
    """The serve's answer in the shape ``classify_pretool_result`` reads.

    The classification table reads ``action``, ``risk_score`` and ``policies``
    off the engine's ``EvalResult``; the serve's typed answer carries the same
    three, so it classifies through the one shared table rather than a copy.
    """

    action: Action
    risk_score: float
    policies: list[PolicyResult]
