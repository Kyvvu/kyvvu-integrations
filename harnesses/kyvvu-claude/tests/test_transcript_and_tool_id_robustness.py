"""A malformed transcript never wedges a session; tool ids stay unique per task.

``make_llm_call_behavior`` runs before the transcript cursor advances, so a
raise there repeated on every later PreToolUse in the session. Transcript
values are coerced to I-JSON and the timestamp is parsed as aware UTC (a naive
one is taken to be UTC; an unparseable one falls back to now).

The engine refuses a duplicate action_id within a task, so a PreToolUse
delivered again for one tool_use_id must not record a second intent, and a
tool_use_id already used in the task is never reused for a new attempt.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude import session_handlers as hooks, session as session_mod
from kyvvu_claude.mapper import make_llm_call_behavior, transcript_timestamp
from kyvvu_engine.schemas import Behavior

from .test_action_id_history import _start_governed_session, _tool_event


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("2026-10-14T09:00:00.123456Z", datetime(2026, 10, 14, 9, 0, 0, 123456, tzinfo=timezone.utc)),
        ("2026-10-14T11:00:00+02:00", datetime(2026, 10, 14, 9, 0, tzinfo=timezone.utc)),
        ("2026-10-14T09:00:00", datetime(2026, 10, 14, 9, 0, tzinfo=timezone.utc)),
    ],
    ids=["zulu", "offset", "naive-is-utc"],
)
def test_transcript_timestamp_is_aware_utc(raw: str, expected: datetime) -> None:
    parsed = transcript_timestamp(raw)
    assert parsed == expected
    assert parsed.utcoffset() is not None and parsed.utcoffset().total_seconds() == 0  # type: ignore[union-attr]


@pytest.mark.parametrize("raw", ["not a time", 12345, None, "", {"a": 1}])
def test_unparseable_transcript_timestamp_falls_back_to_now(raw: Any) -> None:
    before = datetime.now(timezone.utc)
    parsed = transcript_timestamp(raw)
    assert before <= parsed <= datetime.now(timezone.utc)


def test_malformed_llm_call_still_builds_a_valid_behavior() -> None:
    behavior = make_llm_call_behavior(
        llm_call={
            "model": "claude-\ud800",
            "input_tokens": "lots",
            "output_tokens": None,
            "cache_read_tokens": float("nan"),
            "stop_reason": "end\udfff",
            "tool_names": ["Read\ud800"],
            "timestamp": "2026-10-14T09:00:00",
        },
        task_id="t", seq=1, agent_id="a",
    )
    assert behavior.properties["model"] == "claude-�"
    assert behavior.properties["usage"]["total_tokens"] == 0
    assert behavior.output == {"stop_reason": "end�", "proposed_tools": ["Read�"]}
    assert behavior.timestamp == datetime(2026, 10, 14, 9, 0, tzinfo=timezone.utc)
    Behavior.model_validate(behavior.model_dump())


def test_naive_transcript_timestamp_does_not_wedge_later_pre_tool_use(
    tmp_config_dir: Path, tmp_path: Path, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "s-naive")
    transcript = tmp_path / "transcript.jsonl"
    transcript.write_text(json.dumps({
        "type": "assistant",
        "timestamp": "2026-10-14T09:00:00",
        "message": {"model": "m\ud800", "usage": {"input_tokens": 1, "output_tokens": 2}, "content": []},
    }) + "\n")

    for n in (1, 2):
        event = _tool_event("s-naive", "PreToolUse", f"tool-{n}")
        event["transcript_path"] = str(transcript)
        hooks.handle_pre_tool_use(event, config_dir=tmp_config_dir)

    # The malformed model call recorded once (the serve takes each action_id
    # once) under its own timestamp, and both tool intents were recorded on
    # the serve rather than wedging the hook.
    model_steps = [st for st in serve.recorded if st.get("kind") == "step.model"]
    assert len(model_steps) == 1
    assert model_steps[0]["timestamp"].startswith("2026-10-14T09:00:00")
    state = session_mod.load_session("s-naive", config_dir=tmp_config_dir)
    assert state is not None
    assert state.cursor_for(str(transcript)) == 1


def test_redelivered_pre_tool_use_records_one_intent(tmp_config_dir: Path, bind_scripted_serve) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "s-dup")
    for _ in range(2):
        hooks.handle_pre_tool_use(_tool_event("s-dup", "PreToolUse", "tool-7"), config_dir=tmp_config_dir)

    # The serve takes each action_id once: the redelivery is the same intent.
    intent_ids = [st["action_id"] for st in serve.evaluated]
    assert intent_ids.count("tool-7") >= 1  # evaluated; recorded once below

    hooks.handle_post_tool_use(_tool_event("s-dup", "PostToolUse", "tool-7"), config_dir=tmp_config_dir)
    settled = [st for st in serve.recorded if st.get("action_id") == "tool-7"]
    assert len(settled) == 1 and settled[0].get("output", {}).get("status") != "pending"


def test_a_settled_tool_use_id_is_not_reused_by_a_new_attempt(tmp_config_dir: Path, bind_scripted_serve) -> None:
    serve = bind_scripted_serve()
    _start_governed_session(tmp_config_dir, "s-reuse")
    hooks.handle_pre_tool_use(_tool_event("s-reuse", "PreToolUse", "tool-8"), config_dir=tmp_config_dir)
    hooks.handle_post_tool_use(_tool_event("s-reuse", "PostToolUse", "tool-8"), config_dir=tmp_config_dir)
    hooks.handle_pre_tool_use(_tool_event("s-reuse", "PreToolUse", "tool-8"), config_dir=tmp_config_dir)

    # A settled tool_use_id is the one action_id; the serve takes it once.
    ids = [st["action_id"] for st in serve.recorded if st.get("action_id")]
    assert len(ids) == len(set(ids))
    assert ids.count("tool-8") == 1


