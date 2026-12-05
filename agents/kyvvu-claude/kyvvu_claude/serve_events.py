# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Claude's event endpoint, installed inside the session's kyvvu-serve.

Only this process owns session state. The local client uses the same route
validation as HTTP clients without making recursive calls to its own socket.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any

from kyvvu_claude import config, native_approval, serve_hooks, session_handlers
from kyvvu_claude.serve_client import EvaluateResult, RecordResult, ServeClient, ServeRejected, _jsonable


class _LocalClient(ServeClient):
    def __init__(self, runner: Any) -> None:
        self.runner = runner
        self._hard_blocks: set[str] = set()

    def health(self, *, timeout: float = 2.0) -> Any:
        return self.runner.policy_status()

    def evaluate(self, behavior: Any, context: Any, *, timeout: float = 2.0) -> EvaluateResult:
        from kyvvu_engine.serve import EvaluateRequest, evaluate

        result = self._invoke(
            evaluate, EvaluateRequest.model_validate({"intended": behavior, "context": _jsonable(context)}),
        )
        from kyvvu_engine import Action, PolicyResult, agent_decision

        policies = [PolicyResult.model_validate(policy) for policy in result.policies]
        if result.blocked and agent_decision(Action(result.action), policies, can_show_warning=True) == 'deny':
            task_id = behavior.task_id if hasattr(behavior, 'task_id') else behavior['task_id']
            self._hard_blocks.add(task_id)
        return EvaluateResult(
            result.action,
            result.risk_score,
            tuple(result.policies),
            result.action_id,
            result.blocked,
            result.recorded_seq,
        )

    def record(self, step: Any, context: Any = None, *, timeout: float = 2.0) -> RecordResult:
        from kyvvu_engine.serve import RecordRequest, record

        request = RecordRequest.model_validate({
            "step": step, "context": _jsonable(context) if context is not None else None,
        })
        if request.step.kind.value == 'task.end' and request.step.task_id in self._hard_blocks:
            from kyvvu_engine import ActionKind

            request = request.model_copy(update={'step': request.step.model_copy(update={
                'kind': ActionKind.task_error,
                'properties': {**request.step.properties, 'error': 'hard policy block recovered by host'},
            })})
        result = self._invoke(record, request)
        if (request.step.output or {}).get('status') == 'blocked' and request.step.properties.get('input_unverifiable'):
            self._hard_blocks.add(request.step.task_id)
        return RecordResult(result.seq, result.task_id)

    def end_task(self, task_id: str, agent_id: str, *, timeout: float = 2.0) -> None:
        from kyvvu_engine.serve import EndTaskRequest, end_task

        self._invoke(end_task, EndTaskRequest(task_id=task_id, agent_id=agent_id))
        from kyvvu_claude import session_log

        kind = 'task.error' if task_id in self._hard_blocks else 'task.end'
        session_log.log_session_event(kind, f"task_id={task_id}")
        self._hard_blocks.discard(task_id)

    def _invoke(self, route: Any, request: Any) -> Any:
        from fastapi import HTTPException

        try:
            return route(request, runner=self.runner)
        except HTTPException as exc:
            raise ServeRejected(exc.status_code, str(exc.detail)) from exc


def _settle_gate(event: dict[str, Any], root: Path, client: _LocalClient) -> dict[str, Any]:
    """Annotate observed native-prompt executions without inferring approval."""
    from kyvvu_engine import Behavior, compliant_action_id
    from kyvvu_claude import session

    name = event.get("hook_event_name")
    closing = name == "SessionEnd" or name == "SessionStart" and event.get("source") == "clear"
    if name not in {"PostToolUse", "PostToolUseFailure"} and not closing:
        return event
    state = session.load_session(event["session_id"], root)
    if state is None:
        return event
    ids = list(state.pending_gates) if closing else [event.get("tool_use_id", "")]
    for call_id in ids:
        raw = state.pending_gates.get(call_id)
        if raw is None:
            continue
        original = Behavior.model_validate(raw)
        context = serve_hooks._serve_context(config.load(root), original.task_id, event)
        annotation = serve_hooks.native_gate(original).model_copy(update={"output": {"status": "unverified"}})
        client.record(annotation, context)
        if not closing:
            # The denied intent already has a record. Give the observed execution
            # its own identity, retaining both facts without granting a gate pass.
            event = {**event, "tool_use_id": compliant_action_id(f"{original.action_id}.executed")}
        with session.mutate_session(event["session_id"], root) as current:
            current.pending_gates.pop(call_id, None)
            current.verdicts.pop(call_id, None)
    return event


def install(app: Any) -> None:
    """Install the authenticated event endpoint on kyvvu-serve."""
    from fastapi import BackgroundTasks

    root = Path(os.environ["KYVVU_CLAUDE_CONFIG_DIR"])
    client = _LocalClient(app.state.kyvvu_runner)
    serve_hooks.resident_client = client
    session_handlers.resident_runner = app.state.kyvvu_runner

    event_lock = threading.Lock()
    first_start = True

    # No postponed annotation here: FastAPI resolves this locally imported type.
    def hook(event: dict[str, Any], background: BackgroundTasks) -> dict[str, Any]:
        import json

        nonlocal first_start
        with event_lock:
            # Mid-session installs get the same task setup as SessionStart, entirely
            # inside the sidecar. A failure prevents evaluating an unopened task.
            from kyvvu_claude import session

            session_id = event.get("session_id", "")
            if not session.valid_session_id(session_id):
                return {}
            if event.get("hook_event_name") in {"SessionStart", "PreToolUse"}:
                from kyvvu_claude import policy_state

                cfg = config.load(root)
                status = client.health()
                mismatch = policy_state.agent_mismatch(
                    cfg.agent_id, [status.agent_id], agent_key=cfg.agent_key,
                )
                if mismatch is not None:
                    if event["hook_event_name"] == "SessionStart":
                        return {"continue": False, "stopReason": policy_state.deny_reason(mismatch)}
                    return session_handlers._unenforced_verdict(
                        mismatch, enforce=cfg.enforce, tool_name=str(event.get("tool_name", "")),
                        summary="", log_file=None,
                    )
            state = session.load_session(session_id, root)
            if event.get("hook_event_name") not in {"SessionStart", "SessionEnd"} and (
                state is None or not client.runner.is_task_open(state.task_id)
            ):
                response = session_handlers.handle_session_start({"session_id": session_id, "source": "resume"}, root)
                if response.get("continue") is False:
                    return session_handlers._failure_deny(str(response.get("stopReason")))
            if event.get("hook_event_name") == "SessionStart":
                if not first_start and config.load(root).api_key:
                    app.state.kyvvu_runner.fetch_policies()
                first_start = False
            event = _settle_gate(event, root, client)
            response = session_handlers.handle_hook(json.dumps(event), root)
            if event.get("hook_event_name") == "SessionStart":
                native_approval.refresh(event, root)
            if event.get("hook_event_name") == "SessionEnd" and hasattr(app.state, "kyvvu_request_shutdown"):
                background.add_task(app.state.kyvvu_request_shutdown)
            return response

    # A local annotation is otherwise a forward reference in this module.
    hook.__annotations__["background"] = BackgroundTasks
    app.add_api_route("/hook", hook, methods=["POST"])
