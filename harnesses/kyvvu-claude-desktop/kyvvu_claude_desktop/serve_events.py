"""The endpoint for Claude hook events, installed inside ``kyvvu-serve``.

``kyvvu-serve --extension kyvvu_claude_desktop.serve_events:install`` adds
``POST /claude-desktop/event`` to the engine's server.
"""
from __future__ import annotations

import logging
import threading
from typing import Any

from kyvvu_claude_desktop import config as config_mod
from kyvvu_claude_desktop.serve_process import add_undelivered
from kyvvu_claude_desktop.sessions import Conversations, logger

EVENT_PATH = "/claude-desktop/event"
ANSWER_SECONDS = 50.0
# These events end a task. Claude waits this long for its delivery, because the
# machine and its network can stop right after them.
CLOSING = {"Stop", "StopFailure", "Interrupt", "SessionEnd"}
DELIVERY_SECONDS = 5.0


def install(app: Any) -> None:
    """Add the endpoint to the kyvvu-serve application."""
    from fastapi import Body, HTTPException

    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(asctime)s [kyvvu] %(message)s", "%H:%M:%S"))
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logging.getLogger("uvicorn.access").addFilter(lambda _record: False)
    runner = app.state.kyvvu_runner
    directory = config_mod.config_dir()
    conversations = Conversations(runner, config_mod.load())
    conversations.start()
    lock = threading.Lock()
    counted = 0

    def deliver() -> None:
        """Wait until the ended task is sent, and keep count of what did not arrive."""
        nonlocal counted
        if not runner.flush(DELIVERY_SECONDS):
            logger.warning("the platform did not answer within %s seconds", DELIVERY_SECONDS)
        with lock:
            status = runner.report_status()
            lost = status.failed + status.dropped - counted
            if lost > 0:
                counted += lost
                add_undelivered(directory, lost)
                logger.warning("%s report(s) did not reach the platform", lost)

    def claude_event(body: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        try:
            answer = conversations.submit(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        name = body["hook_event_name"]
        if name in CLOSING:
            answer.exception(timeout=ANSWER_SECONDS)
            deliver()
            return {}
        if name != "PreToolUse":
            return {}  # Claude does not wait for these
        return answer.result(timeout=ANSWER_SECONDS)

    app.add_api_route(EVENT_PATH, claude_event, methods=["POST"])
