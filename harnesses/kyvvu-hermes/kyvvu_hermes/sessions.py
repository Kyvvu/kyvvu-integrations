"""The task of each Hermes session, and the engine that its steps go to.

A subagent works in the task of its parent, and compaction keeps the task, so
that a policy sees the whole history. The task closes when Hermes closes the
session and the last subagent has stopped.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from kyvvu_engine import ActionKind, Behavior, EvalContext, compliant_task_id

from kyvvu_hermes import config as config_mod
from kyvvu_hermes.mapper import capture_event

logger = logging.getLogger("kyvvu.hermes.serve")


@dataclass
class Call:
    """One tool call between its evaluation and its completion."""

    behavior: Behavior
    digest: str
    state: str  # allowed | warned | ask | denied | refused (at tool_execution)
    engine_recorded: bool = False
    confirmed: bool = False  # tool_execution saw the arguments the tool runs with
    policies: frozenset[str] = frozenset()  # the violated ones


@dataclass
class Session:
    """The open task of one Hermes session and the subagents working in it."""

    task_id: str
    seq: int = 0
    hard_block: bool = False
    accepted: set[str] = field(default_factory=set)  # policies whose warning the user accepted for the session
    calls: dict[str, Call] = field(default_factory=dict)
    used: set[str] = field(default_factory=set)
    children: set[str] = field(default_factory=set)
    closing: dict[str, Any] | None = None
    lock: threading.RLock = field(default_factory=threading.RLock)

    def next_seq(self) -> int:
        self.seq += 1
        return self.seq


class Sessions:
    """Opens and closes the task of each Hermes session, and records steps in it."""

    def __init__(self, runner: Any, cfg: config_mod.Config) -> None:
        self.runner = runner
        self.cfg = cfg
        self.sessions: dict[str, Session] = {}
        self.parents: dict[str, str] = {}  # subagent or compacted session id -> session id that holds the task
        self.subagents: set[str] = set()
        self.guard = threading.Lock()
        self.agent_id = cfg.agent_id or runner.policy_status().agent_id or runner.settings.agent_key or "local-agent"

    # -- engine access -------------------------------------------------------

    def _context(self, task_id: str) -> dict[str, Any]:
        return EvalContext(
            agent_id=self.agent_id, task_id=task_id, environment=self.cfg.environment,
        ).model_dump(mode="json", exclude_none=True)

    def _evaluate(self, behavior: Behavior) -> Any:
        from kyvvu_engine.serve import EvaluateRequest, evaluate

        # The behavior goes in as it is: as JSON it would lose the mark that its step name may be sent to the platform.
        return evaluate(EvaluateRequest.model_validate({
            "intended": behavior, "context": self._context(behavior.task_id),
        }), runner=self.runner)

    def _record(self, behavior: Behavior) -> None:
        from kyvvu_engine.serve import RecordRequest, record

        record(RecordRequest.model_validate({
            "step": behavior, "context": self._context(behavior.task_id),
        }), runner=self.runner)

    def _capture(self, session: Session, event: dict[str, Any], **envelope: Any) -> Behavior:
        return capture_event(
            event, task_id=session.task_id, agent_id=self.agent_id,
            template_path=self.cfg.template_file or None, **envelope,
        )

    # -- sessions ------------------------------------------------------------

    def _root(self, session_id: Any) -> str:
        """The session that holds the task: a subagent works in its parent's."""
        name = str(session_id or "no-session")
        return self.parents.get(name, name)

    def _session(self, data: dict[str, Any], *, started: bool = False) -> Session:
        """Return the session's open task, opening one on its first event."""
        session_id = self._root(data.get("session_id"))
        with self.guard:
            session = self.sessions.get(session_id)
            if session is not None and self.runner.is_task_open(session.task_id):
                return session
            if session is not None:
                logger.warning("session %s was idle too long: its history is gone, a new task starts", session_id)
            # A session first seen without on_session_start was resumed, or this
            # sidecar restarted. Its earlier task is gone, so it gets a new one.
            suffix = "" if started and session is None else f".r{time.time_ns() // 1_000_000}"
            session = Session(task_id=compliant_task_id(f"{session_id}{suffix}"))
            start = {"event": "on_session_start", "session_id": session_id,
                     "model": data.get("model"), "platform": data.get("platform")}
            self._record(self._capture(session, start, seq=session.next_seq()))
            self.sessions[session_id] = session
            return session

    def _finalize(self, data: dict[str, Any]) -> None:
        name = str(data.get("session_id") or "no-session")
        root = self._root(name)
        with self.guard:
            session = self.sessions.get(root)
            if session is None or name in self.subagents:
                return  # a subagent's end is reported by subagent_stop
            if session.children:
                session.closing = data  # subagents still work in this task
                return
            self._forget(root)
        self._close(session, data)

    def _forget(self, root: str) -> None:
        del self.sessions[root]
        self.parents = {name: parent for name, parent in self.parents.items() if parent != root}
        self.subagents &= self.parents.keys()

    def _close(self, session: Session, data: dict[str, Any]) -> None:
        if not self.runner.is_task_open(session.task_id):
            return
        with session.lock:
            closing = self._capture(session, {"event": "on_session_finalize", **data}, seq=session.next_seq())
            if session.hard_block:
                closing = closing.model_copy(update={
                    "kind": ActionKind.task_error,
                    "properties": {
                        **closing.properties, "error": "a step in this task was blocked by policy or ran against it",
                    },
                })
            self._record(closing)
            from kyvvu_engine.serve import EndTaskRequest, end_task

            end_task(EndTaskRequest(task_id=session.task_id, agent_id=self.agent_id), runner=self.runner)

    def _subagent_start(self, data: dict[str, Any]) -> None:
        """Let a subagent work in its parent's task, so that it inherits the history."""
        child, parent = data.get("child_session_id"), data.get("parent_session_id")
        if not child or not parent or child == parent:
            return
        session = self._session({"session_id": parent})
        with self.guard:
            self.parents[str(child)] = self._root(parent)
            self.subagents.add(str(child))
            session.children.add(str(child))

    def _subagent_stop(self, data: dict[str, Any]) -> None:
        child = str(data.get("child_session_id") or "")
        root = self._root(child)
        with self.guard:
            session = self.sessions.get(root)
            if session is None:
                return
            session.children.discard(child)
            closing = session.closing
            if closing is None or session.children:
                return
            self._forget(root)
        self._close(session, closing)

    def _compacted(self, data: dict[str, Any]) -> None:
        """Keep the task when compaction moves a conversation to a new session id."""
        old, new = data.get("old_session_id"), data.get("session_id")
        if old and new and old != new:
            with self.guard:
                root = self._root(old)
                self.parents[str(new)] = root
                if str(old) in self.subagents:
                    self.subagents.add(str(new))
                session = self.sessions.get(root)
                if session is not None and str(old) in session.children:
                    session.children ^= {str(old), str(new)}  # subagent_stop will name the new id
