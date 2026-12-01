"""The hooks keep no on-disk journal of a session's steps (issues #1043/#1044).

The 2026-11-12 decision gives the engine in the session's ``kyvvu-serve``
the one history: it owns the evaluate/record pairing, the
``meta["kyvvu.eval"]`` provenance stamp and the export. The short-lived hook
processes persist only identity and correlation -- session/task ids,
transcript cursors, sub-agent spawn links -- so the session state file is no
longer a shadow copy of the engine's history, and there is no replay cache,
delivery cursor or self-export to re-derive one from.

These tests drive the real hook handlers (``hooks.handle_session_start`` /
``handle_pre_tool_use`` / ``handle_post_tool_use`` / ``handle_session_end``)
against an install configured the way ``kyvvu claude setup`` leaves it, with
the session's serve replaced by a test double at the hook boundary (the
transport is covered by ``test_hooks_routed_through_session_serve.py``; what
is asserted here is what the hooks themselves persist and send).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest

from kyvvu_claude import config as config_mod
from kyvvu_claude import session_handlers as hooks
from kyvvu_claude import serve_hooks
from kyvvu_claude import session as session_mod

_WORKSPACE = "/Users/dev/project"
_SESSION_ID = "shadowless-0000-4000-8000-000000000001"
_TASK_ID = "task-shadowless-1"


class _ScriptedServe:
    """The session's serve, scripted: records what the hooks ask of it.

    The answers are the serve's own: ``/evaluate`` allows, ``/record`` takes
    the step. The point under test is the hook side -- that the steps reach
    the serve exactly once and that the hook persists no history of its own.
    """

    def __init__(self) -> None:
        self.evaluated: list[dict[str, Any]] = []
        self.recorded: list[dict[str, Any]] = []
        self.ended_tasks: list[str] = []

    def health(self, *, timeout: float = 5.0) -> Any:
        return None

    def evaluate(self, behavior: Any, context: Any, *, timeout: float = 10.0) -> Any:
        from kyvvu_claude.serve_client import EvaluateResult

        dumped = behavior.model_dump(mode="json")
        self.evaluated.append(dumped)
        return EvaluateResult(
            action="allow",
            risk_score=0.0,
            policies=(),
            action_id=dumped.get("action_id"),
            blocked=False,
            recorded_seq=None,
        )

    def record(self, step: Any, context: Any = None, *, timeout: float = 10.0) -> Any:
        from kyvvu_claude.serve_client import RecordResult

        dumped = step.model_dump(mode="json")
        self.recorded.append(dumped)
        return RecordResult(seq=len(self.recorded), task_id=dumped.get("task_id", _TASK_ID))

    def end_task(self, task_id: str, agent_id: str, *, timeout: float = 5.0) -> None:
        self.ended_tasks.append(task_id)


def _serve_files(config_dir: Path, session_id: str) -> None:
    """The files a serve-routed SessionStart leaves: the routing gate's markers."""
    serve_dir = config_dir / "serve"
    serve_dir.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:16]
    (serve_dir / f"{digest}.t").write_text("test-token", encoding="utf-8")
    (serve_dir / f"{digest}.s").write_text("", encoding="utf-8")


@pytest.fixture()
def served_install(tmp_path: Path) -> Iterator[tuple[Path, _ScriptedServe]]:
    """An install whose session routes through its serve; the serve is scripted."""
    config_dir = tmp_path / "claude-state"
    config_dir.mkdir(parents=True, exist_ok=True)
    (config_dir / "sessions").mkdir(parents=True, exist_ok=True)
    config_mod.save(
        config_mod.Config(
            api_url="http://platform.invalid",
            api_key="",
            agent_id="claude-code-testhost-tester",
            agent_key="claude-code-testhost-tester",
            enforce=True,
            fail_mode="closed",
            environment="development",
            risk_classification="limited",
            log_location="http://platform.invalid",
            log_format="json",
            incident_location="none",
            policy_file=str(tmp_path / "policies.yaml"),
        ),
        config_dir,
    )
    serve = _ScriptedServe()
    with (
        patch.object(
            serve_hooks,
            "_session_client",
            lambda session_id, cfg, config_dir=None: serve,
        ),
        patch.object(hooks.serve_process, "stop", lambda *args, **kwargs: None),
    ):
        _serve_files(config_dir, _SESSION_ID)
        yield config_dir, serve


def _event(name: str, **fields: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "hook_event_name": name,
        "session_id": _SESSION_ID,
        "cwd": _WORKSPACE,
    }
    base.update(fields)
    return base


def _read_session_file(config_dir: Path, session_id: str) -> dict[str, Any]:
    """The session's one state file, raw: what the hooks actually persisted."""
    path = config_dir / "sessions" / f"{session_id}.json"
    assert path.exists(), f"no session state file for {session_id}: {path}"
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(raw, dict), f"the session state is not a JSON object: {raw!r}"
    return raw


class TestTheSessionFileKeepsNoHistoryShadow:
    """After tool calls, the session file is identity and correlation only."""

    def test_the_state_file_carries_no_history_or_pending_export_after_a_tool_call(
        self, served_install: tuple[Path, _ScriptedServe]
    ) -> None:
        """A Pre+PostToolUse pair leaves a session file with no 'history' or
        'pending_export' key -- the engine owns the session's steps, so the
        hook's only persisted state is what correlates the next hook with it."""
        config_dir, serve = served_install
        with session_mod.mutate_session(_SESSION_ID, config_dir) as state:
            state.task_id = _TASK_ID

        pre = hooks.handle_pre_tool_use(
            _event(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "echo hello"},
                tool_use_id="tool-use-shadow-1",
            ),
            config_dir=config_dir,
        )
        assert (pre.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny", (
            f"the scripted serve's allow did not reach the verdict: {pre}"
        )
        assert serve.evaluated, "the intent never reached the session's serve"

        hooks.handle_post_tool_use(
            _event(
                "PostToolUse",
                tool_name="Bash",
                tool_input={"command": "echo hello"},
                tool_use_id="tool-use-shadow-1",
                tool_output="hello",
            ),
            config_dir=config_dir,
        )
        assert serve.recorded, "the completion never reached the session's serve"

        raw = _read_session_file(config_dir, _SESSION_ID)
        assert "history" not in raw, (
            f"the session file still shadows the engine's history: "
            f"{len(raw['history'])} entries"
        )
        assert "pending_export" not in raw, (
            "the session file still buffers steps for a self-export the "
            "engine now owns"
        )

    def test_the_steps_reach_the_serve_exactly_once_with_their_attempt_id(
        self, served_install: tuple[Path, _ScriptedServe]
    ) -> None:
        """The intent is /evaluate'd and its completion /record'd under the one
        action_id, so the engine's export shows each step exactly once -- no
        second copy replays out of a hook-side journal or pending buffer."""
        config_dir, serve = served_install
        with session_mod.mutate_session(_SESSION_ID, config_dir) as state:
            state.task_id = _TASK_ID

        for index in range(3):
            tool_use_id = f"tool-use-shadow-{index}"
            hooks.handle_pre_tool_use(
                _event(
                    "PreToolUse",
                    tool_name="Bash",
                    tool_input={"command": f"echo {index}"},
                    tool_use_id=tool_use_id,
                ),
                config_dir=config_dir,
            )
            hooks.handle_post_tool_use(
                _event(
                    "PostToolUse",
                    tool_name="Bash",
                    tool_input={"command": f"echo {index}"},
                    tool_use_id=tool_use_id,
                    tool_output=str(index),
                ),
                config_dir=config_dir,
            )

        intent_ids = [step.get("action_id") for step in serve.evaluated]
        completion_ids = [
            step.get("action_id")
            for step in serve.recorded
            if (step.get("kind") or "").startswith("step.")
        ]
        assert len(intent_ids) == 3 and len(set(intent_ids)) == 3, (
            f"three tool calls must evaluate as three distinct attempts: {intent_ids}"
        )
        assert sorted(completion_ids) == sorted(intent_ids), (
            f"each evaluated attempt must settle exactly once; intents "
            f"{intent_ids}, completions {completion_ids}"
        )


class TestASessionFileFromTheJournaledVersionStillLoads:
    """Old-format state (history/pending_export/a .delivered cursor) is not fatal."""

    def test_a_state_file_with_a_history_shadow_loads_and_the_next_hook_works(
        self, served_install: tuple[Path, _ScriptedServe]
    ) -> None:
        """A session file written while the hooks still journaled -- history,
        pending_export, pending_since, counters, and the task's .delivered
        delivery cursor beside it -- loads with the shadow ignored, and the
        next hook governs through the session's serve as it would on a file
        the new version wrote."""
        config_dir, serve = served_install
        sessions_dir = config_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)

        # The state file as the journaled version left it: the shadow, the
        # export buffer and the counters, plus the correlation the new version
        # still reads.
        old_step = {
            "kind": "step.exec",
            "step_name": "Bash",
            "task_id": _TASK_ID,
            "seq": 2,
            "action_id": "tool-use-from-the-journaled-version",
            "timestamp": "2026-11-12T10:00:00Z",
            "input_data": {"command": "echo old"},
            "output": {"status": "success"},
            "properties": {},
            "meta": {},
        }
        old_state = {
            "session_id": _SESSION_ID,
            "task_id": _TASK_ID,
            "step_counter": 2,
            "completion_counter": 2,
            "started_at": "2026-11-12T10:00:00Z",
            "created_at_ns": 1,
            "last_activity_at": "2026-11-12T10:00:01Z",
            "history": [old_step],
            "pending_export": [old_step],
            "pending_since": 1763978400.0,
            "trimmed_history_count": 3,
            "transcript_cursors": {"/tmp/transcript.jsonl": 41},  # noqa: S108 - fixture cursor key
            "subagent_links": {"agent-a1": 1},
            "pending_spawn_steps": [1],
            "pending_spawn_by_tag": {},
            "last_spawn_step": 1,
            "policy_cache_untrusted": False,
        }
        (sessions_dir / f"{_SESSION_ID}.json").write_text(
            json.dumps(old_state), encoding="utf-8"
        )
        # The delivery cursor the self-export kept per task.
        delivered = hashlib.sha256(_TASK_ID.encode("utf-8")).hexdigest()
        (sessions_dir / f"{delivered}.delivered").write_text("2", encoding="ascii")

        pre = hooks.handle_pre_tool_use(
            _event(
                "PreToolUse",
                tool_name="Bash",
                tool_input={"command": "echo after-upgrade"},
                tool_use_id="tool-use-after-upgrade",
            ),
            config_dir=config_dir,
        )
        assert (pre.get("hookSpecificOutput") or {}).get("permissionDecision") != "deny", (
            f"the first hook after the upgrade did not govern through the "
            f"session's serve: {pre}"
        )
        assert serve.evaluated, (
            "the intent never reached the session's serve -- the old-format "
            "state file wedged the hook"
        )

        # Loading and persisting the session drops the shadow rather than
        # carrying it forward: the file the next hook leaves behind is the new
        # shape, and the correlation the old file kept survives the trip.
        with session_mod.mutate_session(_SESSION_ID, config_dir) as state:
            state.set_cursor("/tmp/transcript.jsonl", 42)  # noqa: S108 - fixture cursor key

        raw = _read_session_file(config_dir, _SESSION_ID)
        assert "history" not in raw, (
            f"the re-persisted session file still carries the history shadow: "
            f"{sorted(raw)}"
        )
        assert "pending_export" not in raw, (
            f"the re-persisted session file still carries the export buffer: "
            f"{sorted(raw)}"
        )
        cursors = raw.get("transcript_cursors") or {}
        assert cursors.get("/tmp/transcript.jsonl") == 42, (  # noqa: S108 - fixture cursor key
            f"the transcript cursor did not survive the upgrade: {cursors}"
        )
