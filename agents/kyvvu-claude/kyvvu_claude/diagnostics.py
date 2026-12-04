"""Exercise the serve's HTTP stack, including its installed middleware."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path

from kyvvu_claude import config, policy_cache, serve_process, session


def serve_failure(cfg: config.Config, root: Path) -> str | None:
    """Probe the latest session, or build the serve locally when none exists."""
    try:
        sessions = session.live_sessions(root)
        if sessions:
            latest = next(reversed(sessions))
            serve_process._client(serve_process._paths(root, latest)).health()
        else:
            # The command already reports policy state from the real session.
            # Suppress the temporary app's duplicate startup announcement.
            with contextlib.redirect_stderr(io.StringIO()):
                _probe_app(cfg, root)
    except (Exception, SystemExit) as exc:
        return f"{type(exc).__name__}: {exc}"
    return None


def _probe_app(cfg: config.Config, root: Path) -> None:
    from fastapi.testclient import TestClient
    from kyvvu_engine import KyvvuRunner

    # Use the session's local source/cache without a platform fetch or trace export.
    source = ({"policy_file": cfg.effective_policy_file} if cfg.effective_policy_file else
              {"policies": list(policy_cache.read(root).policies)})
    app = KyvvuRunner.create_app(
        api_url="", api_key="", agent_key=cfg.agent_key, log_location="none",
        incident_location="none", **source,
    )
    try:
        with TestClient(app, raise_server_exceptions=False) as client:
            response = client.get("/health")
            response.raise_for_status()
    finally:
        app.state.kyvvu_runner.stop()
