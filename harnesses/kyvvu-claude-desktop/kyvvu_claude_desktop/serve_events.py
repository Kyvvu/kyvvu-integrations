"""The endpoint for Claude hook events, installed inside ``kyvvu-serve``.

``kyvvu-serve --extension kyvvu_claude_desktop.serve_events:install`` adds
``POST /claude-desktop/event`` to the engine's server.
"""
from __future__ import annotations

import logging
from typing import Any

from kyvvu_claude_desktop import config as config_mod
from kyvvu_claude_desktop.sessions import Conversations, logger

EVENT_PATH = "/claude-desktop/event"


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
    conversations = Conversations(app.state.kyvvu_runner, config_mod.load())
    conversations.start()

    def claude_event(body: dict[str, Any] = Body(...)) -> dict[str, Any]:  # noqa: B008
        try:
            conversations.submit(body)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        return {}

    app.add_api_route(EVENT_PATH, claude_event, methods=["POST"])
