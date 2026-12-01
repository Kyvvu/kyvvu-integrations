"""Tests for kyvvu_claude.transcript — reading LLM calls from session transcripts."""

from __future__ import annotations

import json
from pathlib import Path

from kyvvu_claude.transcript import read_new_llm_calls


def _assistant_entry(
    model: str = "claude-sonnet-4-6",
    input_tokens: int = 100,
    output_tokens: int = 50,
    cache_read: int = 0,
    cache_creation: int = 0,
    stop_reason: str = "tool_use",
    tool_names: list[str] | None = None,
    uuid: str = "uuid-1",
    timestamp: str = "2026-06-09T10:00:00.000Z",
) -> str:
    """Build a single assistant transcript JSONL line."""
    content: list[dict[str, object]] = [{"type": "text", "text": "I'll help."}]
    if tool_names:
        for i, name in enumerate(tool_names):
            content.append({"type": "tool_use", "id": f"toolu_{i}", "name": name, "input": {}})
    return json.dumps({
        "type": "assistant",
        "uuid": uuid,
        "timestamp": timestamp,
        "message": {
            "id": "msg_01",
            "role": "assistant",
            "model": model,
            "content": content,
            "stop_reason": stop_reason,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": cache_read,
                "cache_creation_input_tokens": cache_creation,
            },
        },
    })


def _user_entry() -> str:
    """Build a user (tool result) transcript JSONL line."""
    return json.dumps({
        "type": "user",
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_0", "content": "result"}],
        },
    })


class TestReadNewLlmCalls:
    """Transcript reading tests."""

    def test_empty_transcript(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text("")
        calls, total = read_new_llm_calls(p, 0)
        assert calls == []
        assert total == 0

    def test_single_assistant_entry(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text(_assistant_entry(model="claude-opus-4-6", input_tokens=1234, output_tokens=567))
        calls, total = read_new_llm_calls(p, 0)
        assert len(calls) == 1
        assert calls[0]["model"] == "claude-opus-4-6"
        assert calls[0]["input_tokens"] == 1234
        assert calls[0]["output_tokens"] == 567
        assert total == 1

    def test_skips_user_entries(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text(_user_entry() + "\n" + _assistant_entry() + "\n" + _user_entry())
        calls, total = read_new_llm_calls(p, 0)
        assert len(calls) == 1  # Only the assistant entry
        assert total == 3

    def test_skips_assistant_without_usage(self, tmp_path: Path) -> None:
        no_usage = json.dumps({"type": "assistant", "message": {"role": "assistant", "content": []}})
        p = tmp_path / "transcript.jsonl"
        p.write_text(no_usage + "\n" + _assistant_entry())
        calls, total = read_new_llm_calls(p, 0)
        assert len(calls) == 1
        assert total == 2

    def test_incremental_reading(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text(_assistant_entry(uuid="a1") + "\n" + _assistant_entry(uuid="a2"))

        calls1, total1 = read_new_llm_calls(p, 0)
        assert len(calls1) == 2
        assert total1 == 2

        # Append a new entry
        with p.open("a") as f:
            f.write("\n" + _assistant_entry(uuid="a3"))

        calls2, total2 = read_new_llm_calls(p, total1)
        assert len(calls2) == 1
        assert total2 == 3

    def test_extracts_tool_names(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text(_assistant_entry(tool_names=["Read", "Bash"]))
        calls, _ = read_new_llm_calls(p, 0)
        assert calls[0]["tool_names"] == ["Read", "Bash"]

    def test_nonexistent_file(self) -> None:
        calls, total = read_new_llm_calls("/nonexistent/path.jsonl", 0)
        assert calls == []
        assert total == 0

    def test_corrupt_json_line(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text("{corrupt json\n" + _assistant_entry())
        calls, total = read_new_llm_calls(p, 0)
        assert len(calls) == 1  # Corrupt line skipped, valid one processed
        assert total == 2

    def test_extracts_token_counts(self, tmp_path: Path) -> None:
        p = tmp_path / "transcript.jsonl"
        p.write_text(_assistant_entry(
            input_tokens=1000, output_tokens=200,
            cache_read=500, cache_creation=100,
        ))
        calls, _ = read_new_llm_calls(p, 0)
        c = calls[0]
        assert c["input_tokens"] == 1000
        assert c["output_tokens"] == 200
        assert c["cache_read_tokens"] == 500
        assert c["cache_creation_tokens"] == 100
