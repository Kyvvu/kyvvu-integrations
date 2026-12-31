"""Tasks start and end, and the log of a conversation is complete."""
from __future__ import annotations

import json
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from kyvvu_claude_desktop import sessions
from tests.support import Recording


@pytest.fixture
def recording() -> Iterator[Recording]:
    active = Recording()
    yield active
    active.close()


def write(path: Path, *entries: dict[str, Any]) -> str:
    with path.open("a", encoding="utf-8") as handle:
        handle.writelines(json.dumps({"timestamp": "2026-12-31T07:00:00Z", **entry}) + "\n" for entry in entries)
    return str(path)


def user(content: Any) -> dict[str, Any]:
    return {"type": "user", "message": {"content": content}}


def assistant(name: str, *blocks: dict[str, Any]) -> dict[str, Any]:
    return {"type": "assistant", "message": {"id": name, "model": "claude-example", "content": list(blocks)}}


TEXT = {"type": "text", "text": "Answer"}
TOOL = {"type": "tool_use", "name": "Bash"}
RESULT = [{"type": "tool_result", "content": "done"}]


def test_a_turn_is_one_task(recording: Recording) -> None:
    recording.send("SessionStart", source="startup")
    for prompt in ("First", "Second"):
        recording.send("UserPromptSubmit", prompt=prompt)
        recording.tool("Bash", call=prompt, command="ls")
        recording.send("Stop", last_assistant_message="Done")
    turn = ["task.start", "step.message", "step.exec", "step.message", "task.end"]
    assert recording.tasks() == [turn, turn]
    assert {step.properties["conversation"] for step in recording.recorded if step.kind.value == "task.start"} == {
        "contract-session"}


def test_text_between_tool_calls_is_logged_and_the_answer_once(recording: Recording) -> None:
    for _ in range(2):  # the same answer in two turns is two messages
        recording.send("UserPromptSubmit", prompt="Hello")
        recording.send("MessageDisplay", delta="First the files.", index=0, final=True)
        recording.tool("Bash", call="c", command="ls")
        recording.send("MessageDisplay", delta="Done.\n", index=0, final=True)
        recording.send("Stop", last_assistant_message="Done.")
        recording.send("MessageDisplay", delta="Done.", index=0, final=True)  # arrives after Stop
    said = [step.input["text"].strip() for step in recording.recorded if step.step_name == "claude_message"]
    assert said == ["First the files.", "Done."] * 2
    turn = ["task.start", "step.message", "step.message", "step.exec", "step.message", "task.end"]
    assert recording.tasks() == [turn, turn]


def test_what_the_app_adds_is_apart_from_what_the_user_typed(recording: Recording) -> None:
    clock, notes = (f"<system-reminder>{text}</system-reminder>" for text in ("It is\n10:52.", "Notes"))
    recording.send("UserPromptSubmit", prompt=f"{clock}\nWhat is {{{{ name }}}}?\n{notes}")
    assert recording.recorded[-1].output == {"text": "What is {{ name }}?", "app_context": [clock, notes]}
    recording.send("UserPromptSubmit", prompt="An open <system-reminder> tag")
    assert recording.recorded[-1].output == {"text": "An open <system-reminder> tag"}


def test_a_session_start_alone_opens_no_task(recording: Recording) -> None:
    recording.send("SessionStart", source="startup")
    recording.send("SessionEnd", reason="other")
    assert recording.tasks() == []


def test_a_tool_call_without_a_message_opens_a_task(recording: Recording) -> None:
    recording.tool("Bash", command="ls")
    assert recording.tasks() == [["task.start", "step.exec"]]


@pytest.mark.parametrize(("event", "fields", "kind", "properties"), [
    ("Interrupt", {}, "task.end", {"reason": "interrupted"}),
    ("SessionEnd", {"reason": "clear"}, "task.end", {"reason": "clear"}),
    ("StopFailure", {"error": "rate_limit"}, "task.error", {"error": "rate_limit"}),
])
def test_every_end_closes_the_task(
    recording: Recording, event: str, fields: dict[str, Any], kind: str, properties: dict[str, Any],
) -> None:
    recording.send("UserPromptSubmit", prompt="Hello")
    task = recording.recorded[0].task_id
    recording.send(event, **fields)
    assert recording.recorded[-1].kind.value == kind
    assert recording.recorded[-1].properties == properties
    assert not recording.runner.is_task_open(task)


def test_the_engine_closes_a_call_without_a_result(recording: Recording) -> None:
    recording.send("UserPromptSubmit", prompt="Hello")
    recording.send("PreToolUse", tool_name="Bash", tool_input={"command": "sleep 9"}, tool_use_id="call-1")
    task = recording.recorded[0].task_id
    kept: list[Any] = []
    end_task = recording.runner.end_task

    def end(task_id: str, agent_id: str | None = None) -> None:
        kept.extend(recording.runner._engine.get_history(task_id))
        end_task(task_id, agent_id=agent_id)

    recording.runner.end_task = end  # type: ignore[method-assign]
    recording.send("Interrupt")
    call = next(step for step in kept if step.kind.value == "step.exec")
    assert call.task_id == task
    assert call.output == {"status": "abandoned"}
    assert kept[-1].kind.value == "task.end"


def test_messages_from_before_the_first_hook_are_logged_later(recording: Recording, tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", user("First"), assistant("m0", TEXT), user("Second"), assistant("m1", TOOL))
    recording.send("SessionStart", source="resume", transcript_path=path)
    recording.tool("Bash", command="ls")
    names = [step.step_name for step in recording.recorded]
    assert names == ["turn", "user_message", "model_call", "user_message", "model_call", "Bash"]
    messages = [step for step in recording.recorded if step.step_name == "user_message"]
    assert [message.output["text"] for message in messages] == ["First", "Second"]
    assert all(message.properties["logged_later"] for message in messages)
    assert str(recording.recorded[1].timestamp).startswith("2026-12-31 07:00")


def test_a_continued_conversation_is_not_logged_twice(recording: Recording, tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", user("First"), assistant("m0", TOOL), user(RESULT), assistant("m1", TEXT))
    recording.send("SessionStart", source="resume", transcript_path=path)
    recording.send("UserPromptSubmit", prompt="Again", transcript_path=path)
    assert [step.step_name for step in recording.recorded] == ["turn", "user_message"]


def test_the_first_message_is_logged_once(recording: Recording, tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", user("Hello"))
    recording.send("UserPromptSubmit", prompt="Hello", transcript_path=path)
    assert [step.step_name for step in recording.recorded] == ["turn", "user_message"]


def test_a_model_call_in_several_lines_is_one_step(recording: Recording, tmp_path: Path) -> None:
    path = write(tmp_path / "t.jsonl", user("Hello"))
    recording.send("UserPromptSubmit", prompt="Hello", transcript_path=path)
    write(tmp_path / "t.jsonl", assistant("m0", TEXT), assistant("m0", TOOL))
    recording.send("PreToolUse", tool_name="Bash", tool_input={}, tool_use_id="c", transcript_path=path)
    recording.send("PostToolUse", tool_name="Bash", tool_input={}, tool_use_id="c", transcript_path=path)
    calls = [step for step in recording.recorded if step.kind.value == "step.model"]
    assert [(call.output["text"], call.output["proposed_tools"]) for call in calls] == [("Answer", ["Bash"])]
    assert recording.recorded[-1].step_name == "Bash"


def test_one_bad_event_does_not_stop_the_log(recording: Recording) -> None:
    recording.service.start()
    recording.service.submit({"hook_event_name": "PostToolUse", "session_id": 1, "tool_input": {1, 2}})
    recording.service.submit({"hook_event_name": "UserPromptSubmit", "session_id": "s", "prompt": "Hello"})
    recording.service.events.join()
    assert recording.recorded[-1].step_name == "user_message"
    with pytest.raises(ValueError, match="unknown hook event"):
        recording.service.submit({"hook_event_name": "Other"})


@pytest.mark.parametrize(("name", "arguments", "kind", "verb"), [
    ("mcp__memory__memory_read", {"path": ["/a.md", "/b.md"]}, "step.self", "GET"),
    ("mcp__claude_ai__conversation_search", {"query": "house"}, "step.self", "GET"),
    ("Edit", {"file_path": "/work/.env"}, "step.credential", "PATCH"),
    ("mcp__remote-devices__device_stage_files", {"paths": ["/a.txt", "/.env"]}, "step.credential", "GET"),
    ("mcp__remote-browser__browser_form_request", {}, "step.message", "POST"),
    ("mcp__Kyvvu_ROS__complete_task", {}, "step.resource", "PATCH"),
    ("mcp__Notion__notion-spawn-session", {}, "step.resource", "POST"),
    ("mcp__claude_ai__read_research_report", {}, "step.resource", "GET"),
])
def test_what_a_tool_call_is(
    recording: Recording, name: str, arguments: dict[str, Any], kind: str, verb: str,
) -> None:
    recording.tool(name, **arguments)
    step = recording.recorded[-1]
    assert (step.kind.value, step.verb and step.verb.value) == (kind, verb)
    files = arguments.get("path") or arguments.get("paths")
    assert step.properties.get("target", {}).get("paths") == files


def start(recording: Recording, source: str = "startup", entrypoint: str = "remote_cowork") -> None:
    host = {"entrypoint": entrypoint}
    recording.send("SessionStart", source=source, host=host)
    for prompt in ("First", "Second"):
        recording.send("UserPromptSubmit", prompt=prompt, host=host)
        recording.send("Stop", last_assistant_message="Done")


@pytest.mark.parametrize(("source", "entrypoint", "senders"), [
    ("startup", "remote_cowork_trigger", ["trigger", "user"]),
    ("resume", "remote_cowork_trigger", ["user", "user"]),
    ("startup", "remote_cowork", ["user", "user"]),
])
def test_only_the_first_message_of_a_scheduled_task_is_a_trigger(
    recording: Recording, source: str, entrypoint: str, senders: list[str],
) -> None:
    start(recording, source, entrypoint)
    messages = [step for step in recording.recorded if step.step_name == "user_message"]
    assert [message.properties["counterpart"]["kind"] for message in messages] == senders


def test_what_claude_does_after_an_answer_is_a_task_of_its_own(recording: Recording) -> None:
    start(recording)
    recording.tool("mcp__memory__memory_read", path="/a.md")
    recording.tool("mcp__memory__memory_append", call="call-2", path="/a.md")
    recording.send("UserPromptSubmit", prompt="Third")
    turn = ["task.start", "step.message", "step.message", "task.end"]
    assert recording.tasks() == [turn, turn, ["task.start", "step.self", "step.self", "task.end"], turn[:2]]
    starts = [step.properties["background"] for step in recording.recorded if step.kind.value == "task.start"]
    assert starts == [False, False, True, False]


def test_a_background_task_ends_when_claude_is_quiet(recording: Recording, monkeypatch: pytest.MonkeyPatch) -> None:
    def is_open(quiet_seconds: float) -> bool:
        monkeypatch.setattr(sessions, "BACKGROUND_SECONDS", quiet_seconds)
        recording.service._end_background()
        return recording.runner.is_task_open(recording.recorded[-1].task_id)

    recording.send("UserPromptSubmit", prompt="Hello")
    recording.tool("Bash", command="ls")
    assert is_open(0)  # a turn waits for its answer, however long Claude is quiet
    recording.send("Stop", last_assistant_message="Done")
    call = {"tool_name": "Bash", "tool_input": {"command": "sleep 60"}, "tool_use_id": "call-2"}
    recording.send("PreToolUse", **call)
    assert is_open(0)  # a call is running
    recording.send("PostToolUse", **call, tool_response="done")
    assert is_open(30)
    assert not is_open(0)
    assert recording.recorded[-1].properties == {"reason": "background"}


def test_a_background_task_ends_without_another_event(recording: Recording, monkeypatch: pytest.MonkeyPatch) -> None:
    start(recording)
    monkeypatch.setattr(sessions, "BACKGROUND_SECONDS", 0.1)
    recording.service.start()
    for name in ("PreToolUse", "PostToolUse"):
        recording.service.submit({"hook_event_name": name, "session_id": "contract-session", "tool_name": "Bash",
                                  "tool_input": {"command": "ls"}, "tool_use_id": "call-1"}).result(timeout=5)
    deadline = time.monotonic() + 10
    while recording.recorded[-1].kind.value != "task.end" and time.monotonic() < deadline:
        time.sleep(0.05)
    assert recording.recorded[-1].properties == {"reason": "background"}


def test_a_call_is_logged_at_its_start_also_when_it_waited_for_the_user(recording: Recording) -> None:
    recording.send("UserPromptSubmit", prompt="Hello")
    call = {"tool_name": "AskUserQuestion", "tool_input": {}, "tool_use_id": "call-1"}
    recording.send("PreToolUse", **call)
    time.sleep(0.2)
    recording.send("PostToolUse", **call, tool_response="yes", duration_ms=1)
    assert recording.recorded[-1].timestamp == recording.started[-1].timestamp
