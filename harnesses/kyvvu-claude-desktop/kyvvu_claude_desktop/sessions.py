"""From the hook events of a conversation to the tasks and steps of the engine.

A task is one turn: it starts with a message of the user and ends when Claude
has answered. The engine sends the steps of a task when the task ends, and the
machine that runs a conversation can disappear without notice. A task per turn
keeps everything up to the last answer. ``properties.conversation`` connects
the turns.

Claude can go on after an answer, for example to save its memory. No message and
no ``Stop`` event belong to that, so it is a task of its own, which ends when
Claude is quiet for ``BACKGROUND_SECONDS``.

The engine holds the task: its steps, their order, and the tool calls that have
started and not finished. It also decides about each tool call. This module only
knows which task is open, which calls are running and which questions to the user are open.
"""
from __future__ import annotations

import logging
import queue
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from kyvvu_engine import (
    Action,
    Behavior,
    EvalContext,
    EvalResult,
    KyvvuBlockedError,
    compliant_action_id,
    compliant_task_id,
    harness_decision,
)
from kyvvu_templates import limits
from kyvvu_templates.limits import MappingError

from kyvvu_claude_desktop.config import Config
from kyvvu_claude_desktop.mapper import capture_event
from kyvvu_claude_desktop.transcript import Transcript

logger = logging.getLogger("kyvvu.claude_desktop")
HANDLERS = {
    "SessionStart": "", "UserPromptSubmit": "_prompted", "MessageDisplay": "_displayed", "PreToolUse": "_tool_started",
    "PostToolUse": "_tool_finished", "PostToolUseFailure": "_tool_finished", "PermissionDenied": "_tool_finished",
    "Stop": "_answered", "StopFailure": "_failed", "Interrupt": "_interrupted", "SessionEnd": "_session_end",
}
BACKGROUND_SECONDS = 30.0


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _time(event: dict[str, Any]) -> datetime:
    """When it happened: the time in the event, or the start of a tool call that just ended."""
    if event.get("timestamp"):
        try:
            parsed = datetime.fromisoformat(str(event["timestamp"]))
        except ValueError:
            return _now()
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    duration = event.get("duration_ms")
    return _now() - timedelta(milliseconds=duration if isinstance(duration, (int, float)) else 0)


def _split_message(event: dict[str, Any]) -> dict[str, Any]:
    """Add what the user typed, and apart from it the blocks that the app put in the same message."""
    text = str(event.get("prompt") or event.get("text") or "")
    parts = re.split(r"(<system-reminder>.*?</system-reminder>)", text, flags=re.DOTALL)
    return {**event, "typed": "".join(parts[::2]).strip(), "app_context": parts[1::2]}


def _list_files(event: dict[str, Any]) -> dict[str, Any]:
    """Add the files of a tool that takes several in one call, in the three forms that the app's tools use."""
    arguments = event.get("tool_input")
    if not isinstance(arguments, dict):
        return event
    lists = [arguments[name] for name in ("path", "paths", "files") if isinstance(arguments.get(name), list)]
    paths = [file.get("devicePath") if isinstance(file, dict) else file for files in lists for file in files]
    return {**event, "paths": paths} if paths else event


def _answer(decision: str, reason: str) -> dict[str, Any]:
    """What a PreToolUse hook returns to Claude: ``ask`` the user, or ``deny`` the call."""
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": f"[kyvvu] {reason}",
    }}


@dataclass
class Conversation:
    """Where one conversation is."""

    task_id: str = ""  # the open task
    phase: Literal["new", "turn", "answered"] = "new"  # no message yet, working on one, or done with it
    last_event: float = 0.0  # on the monotonic clock
    started: dict[str, Any] = field(default_factory=dict)  # the last SessionStart event
    transcript: Transcript | None = None  # None: not read yet
    said: str = ""  # the last text of Claude in this turn
    running: dict[str, datetime] = field(default_factory=dict)  # calls without a result, and when they started
    asked: dict[str, list[str]] = field(default_factory=dict)  # calls the user was asked about, and the policies


class Conversations:
    """Records the hook events of every conversation on this machine."""

    def __init__(self, runner: Any, config: Config) -> None:
        self.runner = runner
        self.config = config
        self.agent_id = config.agent_id or runner.policy_status().agent_id or runner.settings.agent_key or "local-agent"
        self.conversations: dict[str, Conversation] = {}
        self.events: queue.Queue[tuple[dict[str, Any], Future[dict[str, Any]]]] = queue.Queue()

    def start(self) -> None:
        """Handle submitted events one by one in the background."""
        threading.Thread(target=self._work, daemon=True, name="kyvvu-claude-desktop").start()

    def submit(self, event: dict[str, Any]) -> Future[dict[str, Any]]:
        """Queue one event. The result is the answer to Claude, which only a PreToolUse waits for."""
        if event.get("hook_event_name") not in HANDLERS:
            raise ValueError(f"unknown hook event {event.get('hook_event_name')!r}")
        answer: Future[dict[str, Any]] = Future()
        self.events.put((event, answer))
        return answer

    def _work(self) -> None:
        while True:
            self._end_background()
            try:
                event, answer = self.events.get(timeout=1)
            except queue.Empty:
                continue
            try:
                answer.set_result(self.handle(event))
            except Exception as exc:  # noqa: BLE001 - one event must not stop the log of the next ones
                logger.exception("%s was not recorded", event.get("hook_event_name"))
                answer.set_exception(exc)
            finally:
                self.events.task_done()

    def _end_background(self) -> None:
        """End the tasks of what Claude did after an answer, when it is quiet."""
        quiet_since = time.monotonic() - BACKGROUND_SECONDS
        for conversation in self.conversations.values():
            if conversation.phase == "answered" and not conversation.running and conversation.last_event <= quiet_since:
                try:
                    self._close(conversation, "background")
                except Exception:  # noqa: BLE001 - one conversation must not stop the log of the others
                    logger.exception("a background task was not ended")

    def handle(self, event: dict[str, Any]) -> dict[str, Any]:
        """Record one hook event and return the answer to Claude; an empty one changes nothing."""
        conversation = self.conversations.setdefault(str(event.get("session_id") or "no-session"), Conversation())
        conversation.last_event = time.monotonic()
        logger.info("%s %s", event["hook_event_name"], event.get("tool_name") or event.get("reason") or "")
        if event["hook_event_name"] == "SessionStart":
            conversation.started = event
        self._read_transcript(conversation, event)
        if handler := HANDLERS[event["hook_event_name"]]:
            return getattr(self, handler)(conversation, event) or {}
        return {}

    # -- engine access ---------------------------------------------------------

    def _map(self, conversation: Conversation, event: dict[str, Any], action: str = "") -> Behavior:
        """Apply the behavior template to one event."""
        limits.data_size(event.get("tool_input"))
        return capture_event(
            _list_files(event), task_id=conversation.task_id, agent_id=self.agent_id, timestamp=_time(event),
            action_id=compliant_action_id(action or f"{event['hook_event_name']}.{uuid4().hex[:12]}"),
            template_path=self.config.template_file or None,
        )

    def _step(self, conversation: Conversation, event: dict[str, Any], action: str = "") -> Behavior:
        """Map one event; an event that cannot be mapped becomes an unknown step."""
        try:
            return self._map(conversation, event, action)
        except MappingError as exc:
            logger.warning("%s could not be mapped: %s", event.get("tool_name") or event["hook_event_name"], exc)
            return self._map(conversation, {
                "hook_event_name": "unmapped", "tool_name": str(event.get("tool_name") or "")[:200],
                "error": str(exc)[:500],
            }, action)

    def _evaluate(self, step: Behavior) -> EvalResult:
        """Let the engine check a step before it happens. The engine records a refused step itself."""
        intended = step.model_copy(update={"output": None})
        try:
            result: EvalResult = self.runner.evaluate(intended, self._context(intended))
        except KyvvuBlockedError as exc:
            return exc.result
        return result

    def _record(self, conversation: Conversation, event: dict[str, Any], action: str = "") -> None:
        step = self._step(conversation, event, action)
        self.runner.record(step, self._context(step))

    def _context(self, step: Behavior) -> EvalContext:
        return EvalContext(agent_id=self.agent_id, task_id=step.task_id, environment=self.config.environment)

    # -- tasks -----------------------------------------------------------------

    def _open(self, conversation: Conversation, event: dict[str, Any]) -> None:
        """Start a task when none is open."""
        if conversation.task_id and self.runner.is_task_open(conversation.task_id):
            return
        name = str(event.get("session_id") or "no-session")
        conversation.task_id = compliant_task_id(f"{name}.{uuid4().hex[:8]}")
        logger.info("task %s starts", conversation.task_id)
        self._record(conversation, {
            **conversation.started, "session_id": name, "hook_event_name": "turn_start", "host": event.get("host"),
            "background": conversation.phase == "answered",
            "transcript": conversation.transcript is not None and conversation.transcript.found,
        })

    def _close(self, conversation: Conversation, reason: str, event_name: str = "turn_end") -> None:
        """End the open task. The engine closes tool calls without a result, and sends the task."""
        conversation.phase = "answered"
        if not conversation.task_id or not self.runner.is_task_open(conversation.task_id):
            return
        self._finish_model_call(conversation)
        self._record(conversation, {"hook_event_name": event_name, "reason": reason})
        self.runner.end_task(conversation.task_id, agent_id=self.agent_id)
        logger.info("task %s ends: %s", conversation.task_id, reason)
        conversation.task_id = ""
        conversation.running.clear()
        conversation.asked.clear()

    def _read_transcript(self, conversation: Conversation, event: dict[str, Any]) -> None:
        """Record new model calls, and at the first event the messages from before it."""
        first = conversation.transcript is None
        if conversation.transcript is None:
            conversation.transcript = Transcript()
        entries = conversation.transcript.read(str(event.get("transcript_path") or ""))
        if first:
            # A tool result shows that hooks ran on an earlier machine: these steps are logged already.
            if any(entry["hook_event_name"] == "transcript_tool_result" for entry in entries):
                conversation.transcript.finish()
                return
            if entries and entries[-1].get("text") == event.get("prompt"):
                entries.pop()  # the message that this UserPromptSubmit reports
            entries = [{**entry, "logged_later": True} for entry in entries]
        else:
            entries = [entry for entry in entries if entry["hook_event_name"] == "model_call"]
        for entry in entries:
            self._open(conversation, event)
            message = entry["hook_event_name"] == "transcript_message"
            self._record(conversation, _split_message(entry) if message else entry)

    def _finish_model_call(self, conversation: Conversation) -> None:
        """Record the model call that led to this event, so that it comes first."""
        for entry in conversation.transcript.finish() if conversation.transcript else []:
            self._record(conversation, entry)

    # -- hook events -----------------------------------------------------------

    def _message(self, conversation: Conversation, event: dict[str, Any]) -> None:
        self._open(conversation, event)
        self._finish_model_call(conversation)
        self._record(conversation, event)

    def _prompted(self, conversation: Conversation, event: dict[str, Any]) -> None:
        first = conversation.phase == "new" and conversation.started.get("source") == "startup"
        if conversation.phase == "answered":
            self._close(conversation, "background")
        conversation.phase = "turn"
        conversation.said = ""
        self._message(conversation, {**_split_message(event), "first_message": first})

    def _displayed(self, conversation: Conversation, event: dict[str, Any]) -> None:
        text = str(event.get("delta") or "").strip()
        if not text or (not conversation.task_id and text == conversation.said):
            return  # nothing to log, or the answer of a turn that Stop has closed already
        conversation.said = text
        self._message(conversation, event)

    def _tool_started(self, conversation: Conversation, event: dict[str, Any]) -> dict[str, Any]:
        """Let the engine check the call, and tell Claude to run it, to ask the user or to refuse it."""
        self._open(conversation, event)
        call = str(event.get("tool_use_id") or "")
        step = self._step(conversation, event, call)
        result = self._evaluate(step)
        # Claude cannot show a warning and go on, so a warning is a question to the user.
        decision = harness_decision(result.action, result.policies, can_show_warning=False)
        if decision == "allow":
            if call:
                conversation.running[call] = step.timestamp
            return {}
        policies = [policy.name for policy in result.policies if policy.violated]
        if decision == "ask" and call:
            approval = self._evaluate(self._approval(conversation, call, policies))
            if approval.action is not Action.block:
                conversation.asked[call] = policies
                return _answer("ask", f"Your approval is needed: {', '.join(policies)}")
        return _answer("deny", f"Blocked by policy: {', '.join(policies)}")

    def _tool_finished(self, conversation: Conversation, event: dict[str, Any]) -> None:
        self._open(conversation, event)
        self._finish_model_call(conversation)
        call = str(event.get("tool_use_id") or "")
        ran = event["hook_event_name"] != "PermissionDenied"
        approved = call in conversation.asked and ran
        if started := conversation.running.pop(call, None):
            event = {**event, "timestamp": started.isoformat()}  # the reported duration leaves out waiting for the user
        if call in conversation.asked:
            self._settle(conversation, call, "pass" if ran else "deny", _time(event))
        step = self._step(conversation, event, call)
        try:
            self.runner.record(step, self._context(step))
        except ValueError:
            # The engine refused this call before and has recorded it as blocked.
            if ran:
                name = f"{step.action_id}.{'approved' if approved else 'executed'}"
                step = step.model_copy(update={"action_id": compliant_action_id(name)})
                self.runner.record(step, self._context(step))

    def _approval(self, conversation: Conversation, call: str, policies: list[str], decision: str = "",
                  answered: datetime | None = None) -> Behavior:
        """The question to the user about one tool call, as a gate."""
        return self._map(conversation, {
            "hook_event_name": "approval", "approves": call, "policies": policies, "decision": decision,
            "timestamp": (answered or _now()).isoformat(),
        }, f"{call}.approval")

    def _settle(self, conversation: Conversation, call: str, decision: str, answered: datetime | None = None) -> None:
        """Record the answer of the user. An approved call starts at the moment of the answer."""
        gate = self._approval(conversation, call, conversation.asked.pop(call), decision, answered)
        self.runner.record(gate, self._context(gate))

    def _answered(self, conversation: Conversation, event: dict[str, Any]) -> None:
        # Claude has no event for a call that the user refused: Claude went on, and the call did not run.
        for call in list(conversation.asked):
            self._settle(conversation, call, "deny")
        # Stop repeats the last message that MessageDisplay reported.
        text = str(event.get("last_assistant_message") or "").strip()
        if not text or text != conversation.said:
            self._message(conversation, event)
        conversation.said = text
        self._close(conversation, "answered")

    def _failed(self, conversation: Conversation, event: dict[str, Any]) -> None:
        self._close(conversation, str(event.get("error") or "api_error"), "turn_failed")

    def _interrupted(self, conversation: Conversation, _event: dict[str, Any]) -> None:
        self._close(conversation, "interrupted")

    def _session_end(self, conversation: Conversation, event: dict[str, Any]) -> None:
        self._close(conversation, str(event.get("reason") or "session_end"))
        self.conversations.pop(str(event.get("session_id") or "no-session"), None)
