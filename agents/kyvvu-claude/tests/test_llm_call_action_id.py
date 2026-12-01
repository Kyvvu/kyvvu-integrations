"""LLM-call steps carry a deterministic ``action_id`` derived from the transcript.

Every ``step.*`` must have an ``action_id`` that is unique in its task, and the
same transcript line must map to the same id whether it is read live or again
later. The id comes from the transcript entry's ``uuid``; an entry without one
falls back to the line's position. An entry seen again is recorded once.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from kyvvu_engine._identifiers import check_action_id

from kyvvu_claude import config as config_mod
from kyvvu_claude import session as session_mod
from kyvvu_claude.session_handlers import handle_pre_tool_use
from kyvvu_claude.mapper import make_llm_call_behavior
from kyvvu_claude.transcript import llm_call_action_id, read_new_llm_calls



def _line(uuid: Any = "0f0e-uuid-1") -> str:
    entry: dict[str, Any] = {
        "type": "assistant",
        "timestamp": "2026-06-09T10:00:00.000Z",
        "message": {
            "id": "msg_01",
            "model": "claude-sonnet-4-6",
            "content": [],
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 1, "output_tokens": 1},
        },
    }
    if uuid is not None:
        entry["uuid"] = uuid
    return json.dumps(entry)


@pytest.fixture()
def initialized_config(tmp_config_dir: Path) -> config_mod.Config:
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        enforce=True,
        environment="development",
        risk_classification="limited",
    )
    config_mod.save(cfg, config_dir=tmp_config_dir)
    (tmp_config_dir / "policy_cache.json").write_text(json.dumps({
        "fetched_at": "2099-01-01T00:00:00Z",
        "etag": "",
        "api_url": "http://localhost:8000",
        "policies": [],
    }))
    return cfg


def test_reading_a_line_twice_yields_the_same_action_id(tmp_path: Path) -> None:
    transcript = tmp_path / "t.jsonl"
    transcript.write_text(_line() + "\n" + _line(uuid=None) + "\n")
    first, _ = read_new_llm_calls(transcript, 0)
    again, _ = read_new_llm_calls(transcript, 0)
    assert [c["action_id"] for c in first] == [c["action_id"] for c in again]
    assert first[0]["action_id"] == "llm:0f0e-uuid-1"
    # No uuid: the line's position decides, still deterministically.
    assert first[1]["action_id"] == llm_call_action_id(None, transcript, 1)
    assert first[0]["action_id"] != first[1]["action_id"]


@pytest.mark.parametrize("uuid", ["has spaces/and_slashes", 42, "", None])
def test_any_uuid_value_maps_to_a_valid_action_id(tmp_path: Path, uuid: Any) -> None:
    action_id = llm_call_action_id(uuid, tmp_path / "t.jsonl", 3)
    assert check_action_id(action_id) == action_id
    assert action_id == llm_call_action_id(uuid, tmp_path / "t.jsonl", 3)


def test_behavior_takes_the_transcript_id_and_is_never_without_one() -> None:
    step = make_llm_call_behavior({"action_id": "llm:abc"}, "task-1", 1)
    assert step.action_id == "llm:abc"
    hand_built = make_llm_call_behavior({"model": "m"}, "task-1", 1)
    assert hand_built.action_id


def test_hooks_record_the_derived_id_and_skip_a_line_seen_again(
    tmp_config_dir: Path, initialized_config: config_mod.Config, bind_scripted_serve,
) -> None:
    serve = bind_scripted_serve()
    session_mod.create_session("s-llm-id", config_dir=tmp_config_dir)
    transcript = tmp_config_dir / "transcript.jsonl"
    # The second line has no uuid: it gets its positional id. The third repeats
    # the first entry and is the same call.
    transcript.write_text(_line("u-1") + "\n" + _line(None) + "\n" + _line("u-1") + "\n")
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "s-llm-id",
        "tool_name": "Read",
        "tool_input": {"file_path": "/x.py"},
        "transcript_path": str(transcript),
    }
    handle_pre_tool_use(event, config_dir=tmp_config_dir)

    # The transcript's model calls were recorded on the serve, each under the
    # id derived from its transcript entry (the repeat is the same call).
    model_ids = [st["action_id"] for st in serve.recorded if st.get("kind") == "step.model"]
    assert model_ids == ["llm:u-1", llm_call_action_id(None, transcript, 1)]

    # A cursor that slipped back re-reads both lines: the serve takes each
    # derived id once, so nothing is recorded twice.
    state = session_mod.load_session("s-llm-id", config_dir=tmp_config_dir)
    assert state is not None
    state.set_cursor(str(transcript), 0)
    session_mod.update_session(state, config_dir=tmp_config_dir)
    handle_pre_tool_use({**event, "tool_input": {"file_path": "/y.py"}}, config_dir=tmp_config_dir)
    final_ids = [st["action_id"] for st in serve.recorded if st.get("kind") == "step.model"]
    assert final_ids == model_ids
