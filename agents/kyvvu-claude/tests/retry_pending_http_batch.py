"""Retry a saved HTTP batch in a fresh interpreter for crash-recovery tests."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest.mock import patch
from _accepted_response import AcceptedResponse

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks, session as session_mod


def main() -> None:
    config_dir = Path(sys.argv[1])
    session_id = sys.argv[2]
    cfg = config_mod.load(config_dir)
    state = session_mod.load_session(session_id, config_dir)
    assert state is not None
    snapshot = (state.task_id, tuple(state.pending_export or []))
    requests: list[dict] = []

    def accept_batch(request, timeout):
        body = json.loads(request.data)
        requests.append({
            "url": request.full_url,
            "headers": {name.lower(): value for name, value in request.header_items()},
            "body": body,
        })
        response = {"steps_logged": len(body["steps"]), "hash_tail": "accepted"}
        return AcceptedResponse(json.dumps(response).encode("utf-8"))

    with patch("urllib.request.urlopen", side_effect=accept_batch):
        hooks._flush_post_threshold(cfg, session_id, snapshot, config_dir)

    saved = session_mod.load_session(session_id, config_dir)
    assert saved is not None
    print(json.dumps({
        "requests": requests,
        "delivered_through": session_mod.delivered_through(saved, config_dir),
    }))


if __name__ == "__main__":
    main()
