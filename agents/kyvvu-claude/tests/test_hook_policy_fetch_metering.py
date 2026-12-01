"""What a hook tells the platform about its policy fetches, for metering.

The platform meters policy fetches per instance. Each instance's fetch opens a
window as long as the ``policy_ttl`` it reports (the platform caps it at one
hour), and the bill is the union of those windows. A hook therefore has to
report:

* ``policy_ttl``: the normal freshness interval, which is the cache max age,
  and never more than an hour. Outages retain the last good set as stale;
* ``instance``: one value for every fetching hook of one Claude Code session,
  so the session's hooks share one window instead of each opening its own,
  and a different value for a different session.

Every hook is its own process. These tests therefore run each hook as a real
subprocess, the way Claude Code does, with a scrubbed environment. An identity
remembered in memory would pass in-process and still differ between two hooks
of one session, and a developer's ``KV_*`` exports must not decide the result.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from tests._platform_server import PlatformServer

from kyvvu_claude import config as config_mod

AGENT_KEY = "claude-code-metering-test"
AGENT_ID = "agent_3f9c2a7b1d4e6f80"
API_KEY = "KvKey-metering-test"
ONE_HOUR = 3600
# The platform's identifier grammar, and the width of its instance column.
_INSTANCE_GRAMMAR = re.compile(r"[A-Za-z0-9._:-]{1,255}")
_HOOK = "from kyvvu_claude.cli import app; app(['hook'])"
_EMPTY_ANSWER = (200, [], {"X-Kyvvu-Agent-Id": AGENT_ID})
_UNAVAILABLE = (503, {"detail": "temporarily unavailable"}, {})


@pytest.fixture()
def platform() -> Iterator[PlatformServer]:
    server = PlatformServer()
    server.policy_replies = [_EMPTY_ANSWER]
    yield server
    server.close()


@pytest.fixture()
def home(tmp_path: Path, platform: PlatformServer) -> Iterator[Path]:
    """A HOME holding an initialised, enforcing kyvvu-claude configuration."""
    config_mod.save(
        config_mod.Config(
            api_url=platform.url,
            api_key=API_KEY,
            agent_key=AGENT_KEY,
            agent_id=AGENT_ID,
            log_location="none",
            incident_location="none",
            enforce=True,
        ),
        config_dir=_config_dir(tmp_path),
    )
    yield tmp_path
    _reap_session_serves(tmp_path)


def _reap_session_serves(home: Path) -> None:
    """Kill the serves the hook subprocesses started; no SessionEnd ever ends them."""
    for pid_file in (_config_dir(home) / "serve").glob("*.p"):
        try:
            os.kill(int(pid_file.read_text().strip()), signal.SIGKILL)
        except (OSError, ValueError):
            pass


def _config_dir(home: Path) -> Path:
    return home / ".kyvvu" / "integrations" / "claude-code"


def _hook_environment(home: Path) -> dict[str, str]:
    """The caller's environment without any Kyvvu override, and HOME isolated."""
    env = {
        name: value
        for name, value in os.environ.items()
        if not name.startswith(("KV_", "KYVVU_"))
    }
    env["HOME"] = str(home)
    return env


def _run_hook(home: Path, event: dict[str, Any]) -> dict[str, Any]:
    """Run one hook the way Claude Code does: a fresh process reading stdin."""
    proc = subprocess.run(  # noqa: S603 - test invokes a fixed local command with no shell
        [sys.executable, "-c", _HOOK],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=60,
        env=_hook_environment(home),
        check=True,
    )
    result: dict[str, Any] = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return result


def _session_start(home: Path, session_id: str | None, source: str = "startup") -> None:
    event: dict[str, Any] = {"hook_event_name": "SessionStart", "source": source}
    if session_id is not None:
        event["session_id"] = session_id
    _run_hook(home, event)


def _pre_tool_decision(home: Path, session_id: str) -> str:
    result = _run_hook(home, {
        "hook_event_name": "PreToolUse",
        "session_id": session_id,
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/README.md"},
    })
    decision: str = result.get("hookSpecificOutput", {}).get("permissionDecision", "allow")
    return decision


def _fetches(platform: PlatformServer) -> list[dict[str, list[str]]]:
    """The query string of every policy fetch the platform received, in order."""
    return [parse_qs(urlsplit(str(get["path"])).query) for get in platform.gets]


def _instance(fetch: dict[str, list[str]]) -> str:
    (value,) = fetch["instance"]
    return value


def _policy_ttl(fetch: dict[str, list[str]]) -> int:
    (value,) = fetch["policy_ttl"]
    return int(value)


def _backdate_last_answer(home: Path, age_seconds: float) -> None:
    """Make the platform's last answer in the policy cache *age_seconds* old."""
    path = _config_dir(home) / "policy_cache.json"
    envelope = json.loads(path.read_text())
    answered = time.time() - age_seconds
    envelope["written_at"] = answered
    envelope["fetched_at"] = (
        datetime.fromtimestamp(answered, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    )
    path.write_text(json.dumps(envelope))


def test_policy_ttl_fits_in_one_metering_hour(
    platform: PlatformServer, home: Path,
) -> None:
    _session_start(home, "a1b2c3d4-ttl")

    (fetch,) = _fetches(platform)
    assert 0 < _policy_ttl(fetch) <= ONE_HOUR


def test_last_good_empty_answer_survives_outage_beyond_reported_policy_ttl(
    platform: PlatformServer, home: Path,
) -> None:
    """The mode table keeps the last good set even beyond the freshness window."""
    _session_start(home, "a1b2c3d4-fetched")
    (fetch,) = _fetches(platform)
    ttl = _policy_ttl(fetch)
    margin = max(5, ttl // 4)
    platform.policy_replies = [_UNAVAILABLE]

    _backdate_last_answer(home, ttl - margin)
    _session_start(home, "a1b2c3d4-within")
    within = _pre_tool_decision(home, "a1b2c3d4-within")

    _backdate_last_answer(home, ttl + margin)
    _session_start(home, "a1b2c3d4-beyond")
    beyond = _pre_tool_decision(home, "a1b2c3d4-beyond")

    assert within == "allow", f"an answer {ttl - margin}s old is inside the {ttl}s ttl"
    assert beyond == "allow", "an outage retains the last good empty answer regardless of age"


def test_every_fetching_hook_of_one_session_reports_the_same_instance_and_ttl(
    platform: PlatformServer, home: Path,
) -> None:
    session = "9b1e4c2a-7f3d-4e21-a5c8-0d6b9e2f1a47"
    _session_start(home, session, "startup")
    _pre_tool_decision(home, session)
    _session_start(home, session, "compact")
    _session_start(home, session, "resume")

    fetches = _fetches(platform)
    assert len(fetches) == 3, "only the three SessionStarts fetch; a fresh cache is reused"
    assert len({_instance(fetch) for fetch in fetches}) == 1
    assert len({_policy_ttl(fetch) for fetch in fetches}) == 1


def test_each_session_reports_its_own_stable_instance(
    platform: PlatformServer, home: Path,
) -> None:
    _session_start(home, "9b1e4c2a-session-one")
    _session_start(home, "5d7f0a3e-session-two")
    _session_start(home, "9b1e4c2a-session-one", "resume")

    one_first, other, one_again = (_instance(fetch) for fetch in _fetches(platform))
    assert one_first == one_again
    assert other != one_first


def test_the_instance_fits_the_platform_identifier_grammar(
    platform: PlatformServer, home: Path,
) -> None:
    longest_session_id = "A-z_9" * 25 + "x-_"  # 128 characters, every accepted kind
    _session_start(home, longest_session_id)
    _session_start(home, longest_session_id, "resume")

    first, again = (_instance(fetch) for fetch in _fetches(platform))
    assert _INSTANCE_GRAMMAR.fullmatch(first), first
    assert first == again


def test_hooks_without_a_session_id_are_refused_before_starting_a_sidecar(
    platform: PlatformServer, home: Path,
) -> None:
    for _ in range(2):
        response = _run_hook(home, {"hook_event_name": "SessionStart"})
        assert response["continue"] is False
    assert _fetches(platform) == []
    _session_start(home, "9b1e4c2a-session-one")
    (fetch,) = _fetches(platform)
    assert _INSTANCE_GRAMMAR.fullmatch(_instance(fetch))
