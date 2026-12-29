"""The Hermes event endpoint, installed inside ``kyvvu-serve``.

``kyvvu-serve --extension kyvvu_hermes.serve_events:install`` adds
``POST /hermes/event`` to the engine's server. The Hermes plugin sends every
hook to it. This process alone maps events to actions, holds the task state
of each Hermes session (``sessions.py``), and asks the engine for decisions on
tool calls (``calls.py``) and on model calls.
"""
from __future__ import annotations

import logging
from typing import Any
from uuid import uuid4

from kyvvu_engine import compliant_action_id

from kyvvu_hermes import config as config_mod
from kyvvu_hermes.calls import ToolCalls, describe, policy_names
from kyvvu_hermes.sessions import Session, logger

__all__ = ["EVENT_PATH", "Service", "Session", "install"]
EVENT_PATH = "/hermes/event"
MESSAGES = frozenset({"pre_llm_call", "on_steer_drained", "post_llm_call"})


class Service(ToolCalls):
    """Sends each Hermes event to the method that handles it."""

    def _post_api_request(self, data: dict[str, Any]) -> None:
        """Check and record a model call that has already happened.

        The engine decides as for any other step. A violation is logged and
        kept in the trace, because nothing can stop the call any more.
        """
        session = self._session(data)
        with session.lock:
            happened = self._capture(
                session, {"event": "post_api_request", **data}, action_id=compliant_action_id(f"llm-{uuid4().hex}"),
            )
            decision, violated, recorded = self._verdict(happened.model_copy(update={"output": None}))
            if decision == "warn":
                logger.warning("warn   %s  (%s)", describe(happened), policy_names(violated))
            elif decision != "allow":
                logger.error("ran against policy, after the fact: %s  (%s)", describe(happened), policy_names(violated))
                session.hard_block = session.hard_block or self.cfg.enforce
            if recorded:
                # The engine recorded the refused intent; the execution gets its own identity.
                happened = happened.model_copy(update={
                    "action_id": compliant_action_id(f"{happened.action_id}.executed"),
                })
            self._record(happened.model_copy(update={"seq": session.next_seq()}))

    def _message(self, event: str, data: dict[str, Any]) -> None:
        """Record a message of the user or the final answer.

        A subagent gets its task from the agent and answers the agent: those
        are the input and the result of the ``delegate_task`` call.
        """
        session = self._session(data)
        if str(data.get("session_id")) in self.subagents:
            return
        with session.lock:
            self._record(self._capture(
                session, {"event": event, **data},
                action_id=compliant_action_id(f"message-{uuid4().hex}"), seq=session.next_seq(),
            ))

    def handle(self, body: dict[str, Any]) -> dict[str, Any]:
        event = body.get("event")
        data = body.get("data")
        if not isinstance(data, dict):
            raise ValueError("event data must be an object")
        body = {**body, "data": data}
        if event == "pre_tool_call":
            return self._pre_tool_call(body)
        if event == "tool_execution":
            return self._tool_execution(body)
        if event == "post_tool_call":
            self._post_tool_call(data)
        elif event == "post_api_request":
            self._post_api_request(data)
        elif event in MESSAGES:
            self._message(event, data)
        elif event == "post_approval_response":
            self._approval_response(data)
        elif event == "subagent_start":
            self._subagent_start(data)
        elif event == "subagent_stop":
            self._subagent_stop(data)
        elif event == "post_compaction":
            self._compacted(data)
        elif event == "on_session_start":
            self._session(data, started=True)
        elif event == "on_session_finalize":
            self._finalize(data)
        else:
            raise ValueError(f"unknown Hermes event {event!r}")
        return {"decision": "allow", "message": ""}


def install(app: Any) -> None:
    """Add the Hermes event endpoint to the kyvvu-serve application."""
    from fastapi import Body, HTTPException

    if not logger.handlers:
        # One line per decision in the sidecar log (serve.log, readable by its owner only).
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s [kyvvu] %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        # A line per event would bury the decisions. A filter survives uvicorn's own logging setup.
        logging.getLogger("uvicorn.access").addFilter(lambda _record: False)
    service = Service(app.state.kyvvu_runner, config_mod.load())
    app.state.kyvvu_hermes = service

    def hermes_event(body: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        try:
            return service.handle(body)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    app.add_api_route(EVENT_PATH, hermes_event, methods=["POST"])
