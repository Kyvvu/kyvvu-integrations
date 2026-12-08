"""Exercise the serve's HTTP stack, including its installed middleware."""
from __future__ import annotations

import contextlib
import io
from pathlib import Path

from kyvvu_claude import config, policy_cache, serve_lifecycle, serve_process, session


def _session_records(root: Path) -> list[dict[str, object]]:
    records = []
    for path in sorted((root / 'serve').glob('*.lifecycle.json')):
        raw = serve_lifecycle.read(path)
        if raw is None:
            continue
        session_id = str(raw['session_id'])
        paths = serve_process._paths(root, session_id)
        with session._FileLock(paths.lock):
            record = serve_lifecycle.checked(path)
        if record is not None:
            records.append(record)
    return records


def _informational_stop(record: dict[str, object]) -> bool:
    """Only empty stops or completed SessionEnd stops need no active governance."""
    return record['state'] == 'stopped-clean' and (record.get('empty') is True or record.get('session_ended') is True)


def serve_information(root: Path) -> str:
    """Completed sessions and empty stops are informational, even after state removal."""
    return '; '.join(f"session {r['session_id']}: stopped-clean at {r.get('stopped_at')}"
                     for r in _session_records(root) if _informational_stop(r))


def serve_failure(cfg: config.Config, root: Path) -> str | None:
    """Check every persisted lifecycle and every legacy live session."""
    failures = []
    try:
        records = _session_records(root)
        known = {str(r['session_id']) for r in records}
        for record in records:
            paths = serve_process._paths(root, str(record['session_id']))
            if serve_process.cannot_restart(record) and not _informational_stop(record):
                failures.append(str(serve_process._lost(paths, record)))
            elif record['state'] in {'running', 'starting'}:
                try:
                    serve_process._client(paths).health()
                except Exception as exc:
                    failures.append(f"session {record['session_id']}: {exc}; see {paths.log}")
        sessions = session.live_sessions(root)
        for session_id in sessions.keys() - known:
            # Hooks refuse a session without a lifecycle, even if its socket answers.
            failures.append(f"session {session_id}: not governed (no verified serve lifecycle record)")
        if not records and not sessions:
            with contextlib.redirect_stderr(io.StringIO()):
                _probe_app(cfg, root)
    except (Exception, SystemExit) as exc:
        failures.append(f"{type(exc).__name__}: {exc}")
    return '; '.join(failures) or None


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
