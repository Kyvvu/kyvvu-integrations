"""Claude hooks govern a session through that session's one ``kyvvu-serve``.

The per-session design splits the engine out of the hook process: one ``kyvvu
serve`` per Claude session owns the long-lived runner, and the short-lived
hooks map their event to a behavior client-side and call ``POST /evaluate``,
``/record`` and ``/end_task`` on that serve. Provenance follows the split:
the serve's engine records every step with ``meta["kyvvu.eval"]``, so what
the platform exports shows the evaluated policies and the decision; the hook
keeps no on-disk journal of its own.

These tests drive the real handlers -- ``hooks.handle_session_start``,
``handle_pre_tool_use`` and ``handle_post_tool_use`` -- against a session
whose one serve is configured the way ``kyvvu claude setup`` leaves it (a
manifest as the policy source, the platform as the trace sink). The serve is
the real spawned process; the platform is a local mock that retains what it
receives (``tests/_platform_server.py``). Every hook's deadline stops itself:
a hook thread that misses it fails the test rather than blocking on the
serve it started, and the fixture reaps whatever leaked.
"""

from __future__ import annotations

import json
import os
import signal
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

import yaml

from kyvvu_claude import (
    config as config_mod,
    session_handlers as hooks,
    policy_cache,
    session as session_mod,
)
from tests._platform_server import PlatformServer

pytestmark = pytest.mark.skipif(
    not hasattr(os, "kill") or not hasattr(signal, "SIGTERM"),
    reason="a per-session serve process needs POSIX signals",
)

#: Wall-clock budgets, each a little above the limit the design names, so the
#: failure mode is "the behavior is missing", never a loaded host: a spawned
#: serve must answer within its 5 s readiness budget, a kill it within its
#: shutdown budget, and no single hook may hang on either.
_SERVE_DIR_NAME = "serve"
_READINESS_SECONDS = 10.0
_SHUTDOWN_SECONDS = 5.0
_HOOK_SECONDS = 30.0

_WORKSPACE = "/Users/dev/project"
_WARNED_COMMAND = "echo allow-warn"
_RM_COMMAND = "rm -rf /tmp/x"
_MODEL_UUID = "llm-call-a-uuid"


#: The manifest the session's serve enforces. ``{command}`` in the regex is
#: filled per test.
_MANIFEST = """\
name: session-serve-routing
version: 1
policies:
  - name: No recursive delete of tmp x
    description: Deny the dangerous command; nothing about it is temporary.
    rule_type: not
    params:
      condition:
        rule_type: field_matches_regex
        params:
          field: properties.command
          pattern: "rm -rf /tmp/x"
    severity: critical
    enforcement_point: step_execution
  - name: Announce the echo
    description: Warn on the marker command.
    rule_type: not
    params:
      condition:
        rule_type: field_matches_regex
        params:
          field: properties.command
          pattern: "{command}"
    severity: low
    enforcement_point: step_execution
  - name: A heavy model call must be gated
    description: After a big LLM call the next step must pass a human gate.
    rule_type: conditional_successor_required
    params:
      trigger_kinds: [step.model]
      trigger_condition:
        field: properties.usage.total_tokens
        op: above
        value: 1000
      required_kind: step.gate
    severity: critical
    enforcement_point: step_execution
"""


def _serve_dir(config_dir: Path) -> Path:
    return config_dir / _SERVE_DIR_NAME


def _serve_pids(config_dir: Path) -> list[int]:
    """The live pids every session's serve under *config_dir* names."""
    serve_dir = _serve_dir(config_dir)
    if not serve_dir.is_dir():
        return []
    pids: list[int] = []
    for pid_file in serve_dir.glob("*.p"):
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
        except (OSError, ValueError):
            continue
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            continue
        except PermissionError:
            pass
        pids.append(pid)
    return pids


def _stop_serve(pid: int, sig: int = signal.SIGTERM) -> None:
    """Signal the serve and wait its shutdown budget; the last miss is SIGKILL."""
    try:
        os.kill(pid, sig)
    except OSError:
        return
    deadline = time.monotonic() + _SHUTDOWN_SECONDS
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _wait_serve_dead(pid: int) -> None:
    deadline = time.monotonic() + _SHUTDOWN_SECONDS
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            return
        time.sleep(0.05)
    pytest.fail(
        f"the session's serve (pid {pid}) was still running {_SHUTDOWN_SECONDS:.0f}s "
        "after it was stopped"
    )


def _wait_health_answers(socket_path: Path, token_file: Path) -> None:
    """Return once the session's serve answers health(), or fail at the deadline."""
    from kyvvu_claude.serve_client import ServeClient

    deadline = time.monotonic() + _READINESS_SECONDS
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            ServeClient(socket_path, token_file).health(timeout=1.0)
            return
        except Exception as exc:  # not up yet: no socket, refused, unreachable
            last = exc
            time.sleep(0.05)
    pytest.fail(
        f"the session's kyvvu-serve never answered health() within "
        f"{_READINESS_SECONDS:.0f}s ({type(last).__name__}: {last})"
    )


class Session:
    """One Claude Code session over its serve: hooks, and what the platform saw."""

    def __init__(self, install: "Install", session_id: str) -> None:
        self.install = install
        self.session_id = session_id
        self._pre_count = 0
        self._task_id = ""
        self._posts_at_start = 0
        self._serve_files_at_start: set[str] = set()
        self._socket_files_at_start: set[str] = set()

    # -- the hook boundary, as Claude Code drives it --------------------------

    def hook(self, event: dict[str, Any]) -> dict[str, Any]:
        return self.install.hook(event)

    def event(self, name: str, **fields: Any) -> dict[str, Any]:
        base: dict[str, Any] = {
            "hook_event_name": name,
            "session_id": self.session_id,
            "cwd": _WORKSPACE,
        }
        base.update(fields)
        return base

    def start(
        self, source: str = "startup", *, transcript_path: str | None = None
    ) -> dict[str, Any]:
        self._posts_at_start = len(self.install.platform.posts)
        serve_dir = _serve_dir(self.install.config_dir)
        self._serve_files_at_start = {
            path.name for path in serve_dir.glob("*")
        } if serve_dir.is_dir() else set()
        # The socket binds under the per-user runtime dir, not the state dir.
        from kyvvu_claude import serve_process

        socket_dir = serve_process._runtime_socket_dir()
        self._socket_files_at_start = (
            {path.name for path in socket_dir.glob("*")} if socket_dir.is_dir() else set()
        )
        fields: dict[str, Any] = {"source": source}
        if transcript_path is not None:
            fields["transcript_path"] = transcript_path
        result = self.hook(self.event("SessionStart", **fields))
        state = session_mod.load_session(self.session_id, self.install.config_dir)
        if state is not None:
            self._task_id = state.task_id
        return result

    def end(self, reason: str = "other") -> dict[str, Any]:
        return self.hook(self.event("SessionEnd", reason=reason))

    def pre_tool_use(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_use_id: str,
        *,
        transcript_path: str | None = None,
    ) -> dict[str, Any]:
        self._pre_count += 1
        fields: dict[str, Any] = {
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_use_id": tool_use_id,
        }
        if transcript_path is not None:
            fields["transcript_path"] = transcript_path
        return self.hook(self.event("PreToolUse", **fields))

    def post_tool_use(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        tool_use_id: str,
        tool_output: str,
        *,
        transcript_path: str | None = None,
    ) -> dict[str, Any]:
        fields: dict[str, Any] = {
            "tool_name": tool_name,
            "tool_input": tool_input,
            "tool_use_id": tool_use_id,
            "tool_output": tool_output,
        }
        if transcript_path is not None:
            fields["transcript_path"] = transcript_path
        return self.hook(self.event("PostToolUse", **fields))

    # -- what the session can observe of its serve ----------------------------

    def serve_socket(self) -> Path:
        """This session's one socket: the one that appeared at its start, under the runtime dir."""
        from kyvvu_claude import serve_process

        candidates = sorted(serve_process._runtime_socket_dir().glob("*.sock"))
        new = [path for path in candidates if path.name not in self._socket_files_at_start]
        assert len(new) == 1, (
            f"expected the session's one serve socket under the runtime dir, found {new} "
            f"(all: {candidates})"
        )
        return new[0]

    def serve_token_file(self) -> Path:
        return self._serve_files(".t")

    def _serve_files(self, suffix: str) -> Path:
        """This session's one state-dir serve file: the one that appeared at its start."""
        candidates = sorted(_serve_dir(self.install.config_dir).glob(f"*{suffix}"))
        new = [path for path in candidates if path.name not in self._serve_files_at_start]
        assert len(new) == 1, (
            f"expected the session's one serve {suffix} file, found {new} "
            f"(all: {candidates})"
        )
        return new[0]

    def serve_pid(self) -> int:
        """This session's live serve pid: the pid file its own start created."""
        serve_dir = _serve_dir(self.install.config_dir)
        own: list[int] = []
        for pid_file in sorted(serve_dir.glob("*.p")):
            if pid_file.name in self._serve_files_at_start:
                continue
            try:
                pid = int(pid_file.read_text(encoding="utf-8").strip())
            except (OSError, ValueError):
                continue
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                continue
            except PermissionError:
                pass
            own.append(pid)
        assert len(own) == 1, f"expected one live serve for this session, found {own}"
        return own[0]

    def wait_healthy(self) -> None:
        _wait_health_answers(self.serve_socket(), self.serve_token_file())

    def kill_serve(self) -> None:
        """Stop the session's serve mid-task, as a crashed serve would be."""
        _stop_serve(self.serve_pid())

    def transcript(self, lines: list[dict[str, Any]]) -> str:
        """A transcript Claude Code would have written; returns its path."""
        path = self.install.config_dir / f"{self.session_id}.jsonl"
        path.write_text(
            "".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8"
        )
        return str(path)

    # -- the platform's retained copy of the session ----------------------------

    def task_id(self) -> str:
        """The session's task id, learned from the SessionStart we recorded."""
        assert self._task_id, "the session named no task id"
        return self._task_id

    def exported_steps(self) -> list[dict[str, Any]]:
        """The session's steps, in seq order, as the platform retained them.

        A wire step does not carry its task id, so the batch is attributed by
        when it arrived: this session reads the steps the platform retained
        after its own SessionStart. The harness drives sessions sequentially
        and a session reads its export only after it ends, so nothing a later
        session exports is read as this session's.
        """
        steps: list[dict[str, Any]] = []
        for post in self.install.platform.posts[self._posts_at_start:]:
            for step in post.get("steps") or []:
                if isinstance(step, dict):
                    steps.append(step)
        return sorted(
            steps,
            key=lambda step: step.get("seq") if isinstance(step.get("seq"), int) else -1,
        )

    def exported_eval(self, kind: str, step_name: str) -> dict[str, Any]:
        """The provenance of the exported (kind, step_name), or fail with what came."""
        steps = self.exported_steps()
        matches = [
            step
            for step in steps
            if step.get("kind") == kind and step.get("step_name") == step_name
        ]
        assert matches, (
            f"no exported {kind}/{step_name} for the session; the platform saw "
            f"{[(s.get('kind'), s.get('step_name')) for s in steps]}"
        )
        meta = matches[0].get("meta") or {}
        assert "kyvvu.eval" in meta, (
            f"the exported {kind}/{step_name} carries no meta['kyvvu.eval']: {matches[0]}"
        )
        record = meta["kyvvu.eval"]
        assert isinstance(record, dict), f"kyvvu.eval is not a record: {record!r}"
        return record

    def exported_step(self, kind: str, step_name: str) -> dict[str, Any]:
        """The exported (kind, step_name), or fail with what the platform saw."""
        steps = self.exported_steps()
        matches = [
            step
            for step in steps
            if step.get("kind") == kind and step.get("step_name") == step_name
        ]
        assert matches, (
            f"no exported {kind}/{step_name} for the session; the platform saw "
            f"{[(s.get('kind'), s.get('step_name')) for s in steps]}"
        )
        return matches[0]

    def assert_eval(
        self,
        kind: str,
        step_name: str,
        *,
        action: str,
        policy: str,
        violated: bool,
    ) -> dict[str, Any]:
        """The exported step's provenance shows *policy* decided *action*."""
        record = self.exported_eval(kind, step_name)
        assert record.get("action") == action, (
            f"the exported provenance shows action={record.get('action')!r}, "
            f"not {action!r}: {record}"
        )
        entries = record.get("policies") or []
        matches = [entry for entry in entries if entry.get("name") == policy]
        assert matches, (
            f"the exported provenance names no evaluation of {policy!r}: "
            f"{[e.get('name') for e in entries]}"
        )
        assert matches[0].get("violated") is violated, (
            f"the exported provenance must show {policy!r} "
            f"{'violated' if violated else 'satisfied'}: {matches[0]}"
        )
        return record


class Install:
    """A registered install over one mock platform, driven through real hooks."""

    def __init__(self, config_dir: Path, platform: PlatformServer) -> None:
        self.config_dir = config_dir
        self.platform = platform

    def hook(self, event: dict[str, Any]) -> dict[str, Any]:
        """Deliver one hook in a thread, the way the composition calls the handler."""
        box: dict[str, Any] = {}

        def run() -> None:
            box["result"] = hooks.handle_hook(json.dumps(event), config_dir=self.config_dir)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        thread.join(timeout=_HOOK_SECONDS)
        assert not thread.is_alive(), (
            f"{event.get('hook_event_name')} did not answer within {_HOOK_SECONDS:.0f}s"
        )
        return box["result"]

    def session(self, session_id: str) -> Session:
        return Session(self, session_id)


def _write_install(
    config_dir: Path,
    manifest_path: Path,
    platform: PlatformServer,
    *,
    fail_mode: str,
) -> None:
    """The configuration ``kyvvu claude setup`` leaves: a manifest as the policy
    source, the platform as the trace sink, the session's agent as itself."""
    config_dir.mkdir(parents=True, exist_ok=True)
    # The platform's answer to the serve's policy fetch is the manifest, shaped
    # as the platform serves policies.
    document = yaml.safe_load(manifest_path.read_text(encoding="utf-8"))
    platform.policy_replies = [
        (
            200,
            [
                {**policy, "id": index, "enabled": True}
                for index, policy in enumerate(document["policies"], start=1)
            ],
            {"X-Kyvvu-Agent-Id": "claude-code-testhost-tester"},
        )
    ]
    config_mod.save(
        config_mod.Config(
            api_url=platform.url,
            api_key="",
            agent_id="claude-code-testhost-tester",
            agent_key="claude-code-testhost-tester",
            enforce=True,
            fail_mode=fail_mode,
            environment="development",
            risk_classification="limited",
            log_location=platform.url,
            log_format="json",
            incident_location="none",
            policy_file=str(manifest_path),
            flush_threshold=1,
        ),
        config_dir,
    )
    # The envelope the serve reads its set from, shaped as the platform
    # serves it. With no account configured the disk cache is the serve's
    # policy source, so the envelope is what makes a session governed; the
    # in-process hook runner reads its own set from the manifest the config
    # names, so the session's audit journal enforces the same policies.
    policy_cache.write(
        list(yaml.safe_load(manifest_path.read_text(encoding="utf-8"))["policies"]),
        config_dir,
        api_url=platform.url,
        agent_id="claude-code-testhost-tester",
        agent_key="claude-code-testhost-tester",
    )


@pytest.fixture()
def install(tmp_path: Path) -> Iterator[Install]:
    """A registered install whose serve and exports the test observes and reaps."""
    # The serve socket binds under the per-user runtime dir, shared across a
    # host's sessions; point it at this test's own tmpdir so a leaked socket
    # from another run (or a parallel test) is never read as this session's.
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "xdg-runtime"))
    platform = PlatformServer()
    try:
        manifest = tmp_path / "policies.yaml"
        manifest.write_text(_MANIFEST.format(command=_WARNED_COMMAND), encoding="utf-8")
        config_dir = tmp_path / "claude-state"
        _write_install(config_dir, manifest, platform, fail_mode="closed")
        yield Install(config_dir, platform)
    finally:
        for pid in _serve_pids(tmp_path / "claude-state"):
            _stop_serve(pid)
        platform.close()
        monkeypatch.undo()


def _assistant_entry(
    entry_uuid: str,
    *,
    model: str = "claude-opus-4-1",
    input_tokens: int = 600,
    output_tokens: int = 500,
    timestamp: str = "2026-11-12T10:00:00.000Z",
) -> dict[str, Any]:
    return {
        "type": "assistant",
        "uuid": entry_uuid,
        "timestamp": timestamp,
        "message": {
            "model": model,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "cache_read_input_tokens": 0,
                "cache_creation_input_tokens": 0,
            },
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "..."}],
        },
    }


class TestProvenanceThroughTheSessionServe:
    """What a session observes, and what the platform retains, for each verdict.

    The remote trace defaults to metadata-only even with a local policy file,
    so tool names export as action kinds while verdict provenance is retained.
    """

    def test_a_denied_bash_call_is_denied_and_its_export_shows_the_deny(
        self, install: Install
    ) -> None:
        """Under a manifest that blocks ``rm -rf``, the PreToolUse is denied and the
        exported step's ``meta["kyvvu.eval"]`` lists the evaluated policies and
        the deny decision."""
        session = install.session("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()

        response = session.pre_tool_use(
            "Bash", {"command": _RM_COMMAND}, "tool-use-rm-rf"
        )

        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"a PreToolUse for {_RM_COMMAND!r} was not denied: {response}"
        )
        assert "No recursive delete of tmp x" in output.get(
            "permissionDecisionReason", ""
        )

        session.end()
        record = session.assert_eval(
            "step.exec", "Bash", action="block", policy="No recursive delete of tmp x", violated=True
        )
        names = [entry.get("name") for entry in record.get("policies") or []]
        assert "Announce the echo" in names, (
            f"the exported provenance must list every evaluated policy, not "
            f"only the one that blocked: {names}"
        )
        satisfied = [
            entry for entry in record["policies"] if entry.get("name") == "Announce the echo"
        ]
        assert satisfied[0].get("violated") is False, (
            f"the satisfied policy must be shown satisfied: {satisfied[0]}"
        )

    def test_an_allowed_call_and_its_completion_export_one_completed_allow(
        self, install: Install
    ) -> None:
        """An allowed Bash call followed by its PostToolUse exports one completed
        step whose ``meta["kyvvu.eval"]`` shows the allow."""
        session = install.session("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()

        pre = session.pre_tool_use(
            "Bash", {"command": "echo hello"}, "tool-use-allowed"
        )
        assert not (pre.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny", (
            f"the allowed call was denied: {pre}"
        )
        session.post_tool_use(
            "Bash", {"command": "echo hello"}, "tool-use-allowed", "allow-warn"
        )
        session.end()

        steps = [
            step
            for step in session.exported_steps()
            if step.get("kind") == "step.exec" and step.get("step_name") == "Bash"
        ]
        assert len(steps) == 1, (
            f"the preflight and its completion must export as ONE step, "
            f"not {len(steps)}: {steps}"
        )
        step = steps[0]
        output = step.get("output") or {}
        assert output.get("status") == "success", (
            f"the exported step is not the completed outcome: {step}"
        )
        assert output.get("redacted") is True
        assert "raw" in output["keys"]
        assert step["input"]["redacted"] is True
        assert "echo hello" not in json.dumps(step)
        assert "allow-warn" not in json.dumps(step)
        record = session.assert_eval(
            "step.exec", "Bash", action="allow", policy="No recursive delete of tmp x", violated=False
        )
        entries = record.get("policies") or []
        assert "Announce the echo" in [entry.get("name") for entry in entries], (
            f"the allow's provenance must list every evaluated policy: "
            f"{[e.get('name') for e in entries]}"
        )

    def test_three_allowed_calls_export_each_step_exactly_once_with_eval_provenance(
        self, install: Install
    ) -> None:
        """Criterion 1 at the serve boundary: a session of 3 allowed Bash calls
        (Pre+Post each) plus SessionEnd exports each step exactly once on the
        platform, every step stamped ``meta["kyvvu.eval"]``, no duplicate
        ``action_id`` -- including the task boundary, which the close records
        before the serve settles and exports the task."""
        session = install.session("eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()

        calls = [
            ("tool-use-exactly-once-1", "echo one"),
            ("tool-use-exactly-once-2", "echo two"),
            ("tool-use-exactly-once-3", "echo three"),
        ]
        for tool_use_id, command in calls:
            pre = session.pre_tool_use("Bash", {"command": command}, tool_use_id)
            assert not (pre.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny", (
                f"the allowed call {command!r} was denied: {pre}"
            )
            session.post_tool_use("Bash", {"command": command}, tool_use_id, f"{command} output")
        session.end()

        steps = session.exported_steps()
        # (a) Each Bash call exports as exactly one step.exec step.
        exec_steps = [
            step
            for step in steps
            if step.get("kind") == "step.exec" and step.get("step_name") == "Bash"
        ]
        exec_action_ids = [step.get("action_id") for step in exec_steps]
        assert len(exec_action_ids) == 3 and len(set(exec_action_ids)) == 3, (
            f"the 3 allowed calls must export as 3 distinct step.exec steps: "
            f"{exec_action_ids}"
        )
        # (b) Every exported step.* carries the engine's eval provenance: the
        # steps are evaluated before they are recorded; the task boundary is
        # recorded, not evaluated, so it carries no eval stamp.
        for step in steps:
            if not (step.get("kind") or "").startswith("step."):
                continue
            record = step.get("meta", {}).get("kyvvu.eval")
            assert isinstance(record, dict), (
                f"an exported step carries no meta['kyvvu.eval'] record: {step}"
            )
        # (c) No action_id is duplicated across all exported steps, the task
        # boundary included.
        action_ids = [
            step.get("action_id") for step in steps if step.get("action_id") is not None
        ]
        duplicates = sorted({aid for aid in action_ids if action_ids.count(aid) > 1})
        assert not duplicates, (
            f"an action_id was exported more than once: {duplicates}; "
            f"all steps: {[(s.get('kind'), s.get('action_id')) for s in steps]}"
        )
        # The close terminated the task: its boundary is the last export.
        boundary_kinds = [step.get("kind") for step in steps if step.get("kind", "").startswith("task.")]
        assert boundary_kinds == ["task.start", "task.end"], (
            f"the task's boundaries must be its start and its recorded end: "
            f"{[(s.get('kind'), s.get('step_name')) for s in steps]}"
        )

    def test_a_warn_policy_produces_a_warn_verdict_and_warn_provenance(
        self, install: Install
    ) -> None:
        """A warn (a low-severity violation) is allowed with a warn verdict, and the
        exported provenance shows the warn."""
        session = install.session("cccccccc-cccc-4ccc-8ccc-cccccccccccc")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()

        pre = session.pre_tool_use(
            "Bash", {"command": _WARNED_COMMAND}, "tool-use-warn"
        )
        assert not (pre.get("hookSpecificOutput") or {}).get("permissionDecision") == "deny", (
            f"a warn was denied: {pre}"
        )
        session.post_tool_use(
            "Bash", {"command": _WARNED_COMMAND}, "tool-use-warn", "allow-warn"
        )
        session.end()

        record = session.assert_eval(
            "step.exec", "Bash", action="warn", policy="Announce the echo", violated=True
        )
        satisfied = [
            entry
            for entry in record.get("policies") or []
            if entry.get("name") == "No recursive delete of tmp x"
        ]
        assert satisfied and satisfied[0].get("violated") is False, (
            f"the satisfied policy must be shown satisfied beside the warn: "
            f"{record.get('policies')}"
        )

    def test_a_transcript_model_call_arms_the_successor_rule_for_the_next_tool_call(
        self, install: Install
    ) -> None:
        """A model call read from the transcript is recorded before the
        PreToolUse evaluate, so a ``conditional_successor_required`` rule
        fires as it does for the same trace through the decorator integration.

        The SessionStart and the PreToolUse share the session's one
        transcript, as Claude Code delivers them: the heavy model call is on
        it from the start, so it is recorded as the task's own step, and the
        POST-bearing tool call that follows is its successor.
        """
        session = install.session("dddddddd-dddd-4ddd-8ddd-dddddddddddd")
        transcript = session.transcript(
            [_assistant_entry(_MODEL_UUID, input_tokens=600, output_tokens=500)]
        )
        started = session.start(transcript_path=transcript)
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()

        gated = session.pre_tool_use(
            "WebFetch",
            {"url": "https://example.com/data"},
            "tool-use-after-model",
            transcript_path=transcript,
        )
        output = gated.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"the successor rule did not fire on the model call recorded "
            f"before the evaluate: {gated}"
        )
        assert "A heavy model call must be gated" in output.get(
            "permissionDecisionReason", ""
        )

        # The recorded model call is exported, as the decorator integration's trace would have
        # it: the transcript's own entry, completed with its stop reason.
        session.end()
        model_step = session.exported_step("step.model", "step.model")
        assert model_step.get("properties", {}).get("usage", {}).get("total_tokens") == 1100, (
            f"the exported model call is not the transcript's: {model_step}"
        )
        assert model_step.get("output", {}).get("stop_reason") == "end_turn", (
            f"the exported model call is not the recorded completion: {model_step}"
        )

class TestAServeThatIsGoneIsTheFailModeVerdict:
    """Criterion 5: with the serve killed, a governed sub-agent's PreToolUse is the
    configured fail_mode verdict.

    A sub-agent's inner tool calls (``transcript_path`` under ``subagents/``)
    run in the parent's session and task: governed by the parent's serve,
    never by a runner the hook builds itself. That is what makes them the
    honest case for the verdict -- today a hook that cannot reach the serve
    falls back to an in-process runner a sub-agent's session has no policies
    for, which allows regardless of fail_mode. So the closed-mode test is red
    until the routing lands, and the open-mode one stays green through it.
    """

    _SUBAGENT_TRANSCRIPT = ".claude/projects/proj-x/sess/subagents/agent-a1.jsonl"

    def test_closed_mode_denies_when_the_serve_is_gone(self, install: Install) -> None:
        session = install.session("ffffffff-ffff-4fff-8fff-ffffffffffff")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()
        session.kill_serve()
        response = session.pre_tool_use(
            "Bash",
            {"command": _WARNED_COMMAND},
            "tool-use-serve-gone-closed",
            transcript_path=self._SUBAGENT_TRANSCRIPT,
        )
        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"fail_mode=closed did not deny with the serve gone: {response}"
        )
        reason = str(output.get("permissionDecisionReason", ""))
        assert reason.strip(), (
            f"the fail-closed refusal must say what failed, not deny silently: {response}"
        )
        assert ".log" in reason, (
            f"the refusal must name the session's serve log so the failure is "
            f"diagnosable: {reason!r}"
        )

    def test_closed_mode_denies_when_the_serve_is_gone_with_a_model_call_pending(
        self, install: Install
    ) -> None:
        """A transcript model call does not weaken the verdict: the gate the call
        would have armed is the serve's, and with the serve gone there is no
        gate -- so fail_mode=closed refuses rather than re-deriving it from
        the hook's own journal."""
        session = install.session("66666666-6666-4666-8666-666666666666")
        transcript = session.transcript(
            [_assistant_entry(_MODEL_UUID, input_tokens=600, output_tokens=500)]
        )
        started = session.start(transcript_path=transcript)
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()
        session.kill_serve()
        response = session.pre_tool_use(
            "WebFetch",
            {"url": "https://example.com/data"},
            "tool-use-after-dead-serve",
            transcript_path=transcript,
        )
        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"fail_mode=closed did not deny with the serve gone: {response}"
        )

    def test_open_mode_allows_when_the_serve_is_gone(
        self, install: Install, tmp_path: Path
    ) -> None:
        manifest = tmp_path / "open-policies.yaml"
        manifest.write_text(
            _MANIFEST.format(command=_WARNED_COMMAND), encoding="utf-8"
        )
        _write_install(install.config_dir, manifest, install.platform, fail_mode="open")
        session = install.session("12341234-1234-4234-8234-123412341234")
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()
        session.kill_serve()
        response = session.pre_tool_use(
            "Bash",
            {"command": _WARNED_COMMAND},
            "tool-use-serve-gone-open",
            transcript_path=self._SUBAGENT_TRANSCRIPT,
        )
        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") != "deny", (
            f"fail_mode=open denied with the serve gone: {response}"
        )


class TestAToolHookNeverStartsAServe:
    """Starting a session's serve is SessionStart's alone.

    A tool hook in a session whose serve has died reuses a live serve or
    gives the fail_mode verdict; it does not start a replacement. A serve a
    tool hook started would outlive the hook with nothing ever ending it on
    the session's behalf, and the call it was started for would still be
    evaluated against an engine that never saw the session's task.
    """

    def _start_then_kill(self, install: Install, session_id: str) -> Session:
        session = install.session(session_id)
        started = session.start()
        assert "stopReason" not in started, f"the session was refused at start: {started}"
        session.wait_healthy()
        session.kill_serve()
        assert _serve_pids(install.config_dir) == [], "the killed serve is still running"
        return session

    def test_a_pre_tool_use_after_the_serve_died_starts_no_new_serve(
        self, install: Install
    ) -> None:
        session = self._start_then_kill(install, "abababab-abab-4bab-8bab-abababababab")
        response = session.pre_tool_use(
            "Bash", {"command": _WARNED_COMMAND}, "tool-use-no-respawn"
        )
        output = response.get("hookSpecificOutput") or {}
        assert output.get("permissionDecision") == "deny", (
            f"fail_mode=closed did not deny with the serve gone: {response}"
        )
        assert _serve_pids(install.config_dir) == [], (
            "a PreToolUse started a new kyvvu-serve for a session whose serve had "
            f"died; only SessionStart may start one (live: "
            f"{_serve_pids(install.config_dir)})"
        )

    def test_a_post_tool_use_after_the_serve_died_starts_no_new_serve(
        self, install: Install
    ) -> None:
        session = self._start_then_kill(install, "cdcdcdcd-cdcd-4dcd-8dcd-cdcdcdcdcdcd")
        session.post_tool_use(
            "Bash", {"command": _WARNED_COMMAND}, "tool-use-no-respawn-post", "ok"
        )
        assert _serve_pids(install.config_dir) == [], (
            "a PostToolUse started a new kyvvu-serve for a session whose serve had "
            f"died; only SessionStart may start one (live: "
            f"{_serve_pids(install.config_dir)})"
        )


@pytest.mark.real_policy_fetch
@pytest.mark.parametrize('full', [False, True])
def test_platform_default_omits_hook_payloads(install, monkeypatch, full):
    """The actual session serve receives every hook and alone exports the trace."""
    marker = 'private-payload-1065'
    monkeypatch.delenv('KV_LOG_PAYLOADS', raising=False)
    if full:
        monkeypatch.setenv('KV_LOG_PAYLOADS', 'full')
    cfg = config_mod.load(install.config_dir)
    cfg.api_key = 'KvKey-privacy-test'
    cfg.policy_file = ''
    cfg.log_format = 'kv'
    config_mod.save(cfg, install.config_dir)
    install.platform.policy_replies = [(200, [], {
        'X-Kyvvu-Agent-Id': cfg.agent_id,
        'X-Kyvvu-Log-Payloads': 'metadata_only',
    })]
    session = install.session('privacy-session')
    started = session.start()
    assert 'stopReason' not in started, started
    session.wait_healthy()
    session.pre_tool_use('mcp__test__search', {'query': marker}, 'read-1')
    session.post_tool_use('mcp__test__search', {'query': marker}, 'read-1', marker)
    session.end()
    batches = [post for post in install.platform.posts if 'steps' in post]
    assert batches
    assert (marker in json.dumps(batches)) is full
    steps = session.exported_steps()
    assert [step['kind'] for step in steps] == ['task.start', 'step.resource', 'task.end']
    step = steps[1]
    assert step['meta']['kyvvu.eval']['policies'] == []
    if not full:
        assert step['output']['redacted'] is True
