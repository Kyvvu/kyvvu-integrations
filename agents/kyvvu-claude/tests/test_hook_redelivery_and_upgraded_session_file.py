"""A session keeps working across a redelivered hook and across an upgrade.

Claude Code runs one ``kyvvu-claude-hook`` process per hook event, with the
event JSON on stdin and the decision read from stdout. These tests do exactly
that -- real subprocesses of the installed console script under a temporary
``HOME``, each session governed by a real per-session ``kyvvu-serve`` and
exporting to a local mock platform -- and assert what the session and the
platform observe:

- the same PreToolUse (same ``tool_use_id``) delivered twice gets the same
  non-deny verdict both times, and once the call completes and the session
  ends the platform holds exactly one step for that tool use;
- a session state file written by the previous kyvvu-claude version (which
  kept a ``history`` and a ``pending_export`` journal on disk, under a task
  no per-session serve ever opened), with no serve running, does not deny
  the next benign tool call, and that call's step reaches the platform with
  the serve's ``meta["kyvvu.eval"]`` provenance.

Every subprocess carries a timeout a little above the hook's own budget, and
the fixture kills every serve whose argv names this test's temporary tree, so
a missing behaviour fails the test instead of hanging or leaking a server.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
import yaml

from kyvvu_claude import config as config_mod, policy_cache
from tests._platform_server import PlatformServer

pytestmark = [
    pytest.mark.skipif(
        not hasattr(os, "kill") or not hasattr(signal, "SIGTERM"),
        reason="a per-session serve process needs POSIX signals",
    ),
    pytest.mark.skipif(
        not Path("/proc").is_dir(),
        reason="finding this test's serve processes needs Linux /proc",
    ),
]

_HOOK_TIMEOUT_SECONDS = 45.0
_SHUTDOWN_SECONDS = 5.0

_AGENT = "claude-code-testhost-tester"
_WORKSPACE = "/Users/dev/project"
_BENIGN_COMMAND = "ls"

#: A manifest that blocks one command and lets everything else through, so a
#: deny for ``ls`` can only come from the session machinery, never a policy.
_MANIFEST = """\
name: redelivery-and-upgrade
version: 1
policies:
  - name: No recursive delete of tmp x
    description: Deny the dangerous command.
    rule_type: not
    params:
      condition:
        rule_type: field_matches_regex
        params:
          field: properties.command
          pattern: "rm -rf /tmp/x"
    severity: critical
    enforcement_point: step_execution
"""


def _hook_executable() -> str:
    """The installed ``kyvvu-claude-hook`` beside this interpreter, else on PATH."""
    beside = Path(sys.executable).with_name("kyvvu-claude-hook")
    if beside.exists():
        return str(beside)
    found = shutil.which("kyvvu-claude-hook")
    if found is None:  # pragma: no cover - the workspace sync installs it
        pytest.skip("the kyvvu-claude-hook console script is not installed")
    return found


def _cmdline(pid: int) -> list[str]:
    try:
        raw = (Path("/proc") / str(pid) / "cmdline").read_bytes()
    except OSError:
        return []
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part]


def _is_zombie(pid: int) -> bool:
    try:
        stat = (Path("/proc") / str(pid) / "stat").read_text(encoding="utf-8")
    except OSError:
        return True
    return stat.rsplit(")", 1)[-1].split()[0] == "Z"


def _decision(response: dict[str, Any]) -> Any:
    return (response.get("hookSpecificOutput") or {}).get("permissionDecision")


@dataclass
class Install:
    """A setup-shaped install under a temporary HOME, exporting to a mock platform."""

    home: Path
    runtime_dir: Path
    platform: PlatformServer

    @property
    def config_dir(self) -> Path:
        return self.home / ".kyvvu" / "integrations" / "claude-code"

    def configure(self, manifest: Path) -> None:
        """The configuration ``kyvvu claude setup`` leaves, over the mock platform."""
        policies = yaml.safe_load(manifest.read_text(encoding="utf-8"))["policies"]
        self.platform.policy_replies = [
            (
                200,
                [
                    {**policy, "id": index, "enabled": True}
                    for index, policy in enumerate(policies, start=1)
                ],
                {"X-Kyvvu-Agent-Id": _AGENT},
            )
        ]
        config_mod.save(
            config_mod.Config(
                api_url=self.platform.url,
                api_key="",
                agent_id=_AGENT,
                agent_key=_AGENT,
                enforce=True,
                fail_mode="closed",
                environment="development",
                risk_classification="limited",
                log_location=self.platform.url,
                log_format="json",
                incident_location="none",
                policy_file=str(manifest),
                flush_threshold=1,
            ),
            self.config_dir,
        )
        policy_cache.write(
            list(policies),
            self.config_dir,
            api_url=self.platform.url,
            agent_id=_AGENT,
            agent_key=_AGENT,
        )

    def env(self) -> dict[str, str]:
        env = {
            name: value
            for name, value in os.environ.items()
            if not name.startswith("KV_") and name != "KYVVU_CLAUDE_SERVICE"
        }
        env["HOME"] = str(self.home)
        env["XDG_RUNTIME_DIR"] = str(self.runtime_dir)
        return env

    def hook(self, name: str, session_id: str, **fields: Any) -> dict[str, Any]:
        """Run one hook process for the event, as Claude Code does."""
        event: dict[str, Any] = {
            "hook_event_name": name,
            "session_id": session_id,
            "cwd": _WORKSPACE,
        }
        event.update(fields)
        try:
            completed = subprocess.run(  # noqa: S603 - fixed argv, no shell
                [_hook_executable()],
                input=json.dumps(event),
                capture_output=True,
                text=True,
                env=self.env(),
                cwd=str(self.home),
                timeout=_HOOK_TIMEOUT_SECONDS,
            )
        except subprocess.TimeoutExpired:
            pytest.fail(f"{name} did not answer within {_HOOK_TIMEOUT_SECONDS:.0f}s")
        assert completed.returncode == 0, (
            f"the {name} hook exited {completed.returncode}: "
            f"stdout={completed.stdout!r} stderr={completed.stderr!r}"
        )
        decision = json.loads(completed.stdout or "{}")
        assert isinstance(decision, dict), f"the hook printed a non-object: {completed.stdout!r}"
        return decision

    def pre_tool_use(self, session_id: str, tool_use_id: str) -> dict[str, Any]:
        return self.hook(
            "PreToolUse",
            session_id,
            tool_name="Bash",
            tool_input={"command": _BENIGN_COMMAND},
            tool_use_id=tool_use_id,
        )

    def post_tool_use(self, session_id: str, tool_use_id: str) -> dict[str, Any]:
        return self.hook(
            "PostToolUse",
            session_id,
            tool_name="Bash",
            tool_input={"command": _BENIGN_COMMAND},
            tool_use_id=tool_use_id,
            tool_output="README.md\n",
        )

    def exported_steps(self) -> list[dict[str, Any]]:
        steps: list[dict[str, Any]] = []
        for post in self.platform.posts:
            for step in post.get("steps") or []:
                if isinstance(step, dict):
                    steps.append(step)
        return steps

    def exported_bash_steps(self) -> list[dict[str, Any]]:
        """The Bash calls keep their registered tool name under metadata_only."""
        return [
            step
            for step in self.exported_steps()
            if step.get("kind") == "step.exec" and step.get("step_name") == "Bash"
        ]

    def serve_pids(self) -> list[int]:
        tree = str(self.home)
        pids: list[int] = []
        for entry in Path("/proc").iterdir():
            if not entry.name.isdigit():
                continue
            pid = int(entry.name)
            argv = _cmdline(pid)
            if any("kyvvu-serve" in arg for arg in argv) and "--uds" in argv and any(tree in part for part in argv):
                if not _is_zombie(pid):
                    pids.append(pid)
        return sorted(pids)

    def reap(self) -> None:
        for pid in self.serve_pids():
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                continue
        deadline = time.monotonic() + _SHUTDOWN_SECONDS
        while time.monotonic() < deadline and self.serve_pids():
            time.sleep(0.05)
        for pid in self.serve_pids():
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                pass


@pytest.fixture()
def install(tmp_path: Path) -> Iterator[Install]:
    home = tmp_path / "home"
    home.mkdir()
    runtime_dir = tmp_path / "run"
    runtime_dir.mkdir(mode=0o700)
    platform = PlatformServer()
    installed = Install(home=home, runtime_dir=runtime_dir, platform=platform)
    try:
        manifest = tmp_path / "policies.yaml"
        manifest.write_text(_MANIFEST, encoding="utf-8")
        installed.configure(manifest)
        yield installed
    finally:
        installed.reap()
        platform.close()


class TestARedeliveredPreToolUseKeepsItsVerdict:
    """The same PreToolUse delivered twice is one tool call, not two."""

    def test_both_deliveries_get_the_same_non_deny_verdict_and_one_step_is_exported(
        self, install: Install
    ) -> None:
        session_id = "a7a7a7a7-a7a7-47a7-87a7-a7a7a7a7a7a7"
        tool_use_id = "toolu_redelivered_0001"
        started = install.hook("SessionStart", session_id, source="startup")
        assert "stopReason" not in started, f"the session was refused at start: {started}"

        first = install.pre_tool_use(session_id, tool_use_id)
        second = install.pre_tool_use(session_id, tool_use_id)

        assert _decision(first) not in ("deny", "ask"), (
            f"the first delivery of a benign PreToolUse was blocked: {first}"
        )
        assert _decision(second) == _decision(first), (
            "a redelivered PreToolUse (same tool_use_id) got a different verdict "
            f"from the first delivery: first={first} second={second}"
        )

        install.post_tool_use(session_id, tool_use_id)
        install.hook("SessionEnd", session_id, reason="other")

        bash_steps = install.exported_bash_steps()
        assert len(bash_steps) == 1, (
            "a tool call whose PreToolUse was delivered twice must reach the "
            f"platform as exactly one step, got {len(bash_steps)}: {bash_steps}"
        )


#: A session state file as the previous kyvvu-claude version wrote it: the
#: on-disk journal (``history``, ``pending_export``, ``pending_since``,
#: ``completion_counter``) alongside the identity fields, under a task id that
#: no per-session serve has ever opened.
def _old_format_session_file(session_id: str) -> dict[str, Any]:
    task_id = "6f1c0e2a-9b7d-4c3e-8a51-0d2e4f6a8b90"
    journaled_step = {
        "agent_id": _AGENT,
        "task_id": task_id,
        "seq": 1,
        "kind": "step.exec",
        "verb": "execute",
        "step_name": "Bash",
        "action_id": "toolu_before_upgrade_0001",
        "timestamp": "2026-11-11T09:00:00Z",
        "properties": {"command": "pwd"},
        "input": {"command": "pwd"},
        "output": {"result": "/Users/dev/project"},
    }
    return {
        "session_id": session_id,
        "task_id": task_id,
        "step_counter": 1,
        "completion_counter": 1,
        "started_at": "2026-11-11T09:00:00Z",
        "created_at_ns": 1_762_851_600_000_000_000,
        "last_activity_at": "2026-11-11T09:00:05Z",
        "history": [journaled_step],
        "pending_export": [journaled_step],
        "pending_since": 1_762_851_605.0,
        "transcript_cursors": {},
        "subagent_links": {},
        "pending_spawn_steps": [],
        "pending_spawn_by_tag": {},
        "last_spawn_step": None,
        "policy_cache_untrusted": False,
    }


class TestASessionFileFromThePreviousVersionKeepsWorking:
    """An upgrade mid-session does not turn the next tool call into a deny."""

    def test_the_next_benign_tool_call_is_allowed_and_exported_with_provenance(
        self, install: Install
    ) -> None:
        session_id = "b8b8b8b8-b8b8-48b8-88b8-b8b8b8b8b8b8"
        sessions_dir = install.config_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        session_file = sessions_dir / f"{session_id}.json"
        session_file.write_text(json.dumps(_old_format_session_file(session_id)), encoding="utf-8")
        os.chmod(session_file, 0o600)
        assert install.serve_pids() == [], "a serve is already running for the upgraded session"

        tool_use_id = "toolu_after_upgrade_0001"
        response = install.pre_tool_use(session_id, tool_use_id)

        assert _decision(response) not in ("deny", "ask"), (
            "the first benign tool call after an upgrade, on a session file in "
            f"the previous format with no serve running, was blocked: {response}"
        )

        install.post_tool_use(session_id, tool_use_id)
        install.hook("SessionEnd", session_id, reason="other")

        bash_steps = [
            step
            for step in install.exported_bash_steps()
            if step.get("action_id") == tool_use_id
        ]
        assert bash_steps, (
            "the tool call made after the upgrade never reached the platform; it saw "
            f"{[(s.get('kind'), s.get('step_name')) for s in install.exported_steps()]}"
        )
        meta = bash_steps[0].get("meta") or {}
        assert isinstance(meta.get("kyvvu.eval"), dict), (
            "the tool call made after the upgrade was exported without the serve's "
            f"meta['kyvvu.eval'] provenance: {bash_steps[0]}"
        )


class TestAResumedSessionWhoseServeIsGoneKeepsWorking:
    """``claude --resume`` after the session's serve exited does not deny every call.

    The serve exits on its own (idle exit, a reboot, an upgrade), and the
    session file outlives it. A ``resume`` SessionStart spawns a fresh serve
    with an empty engine, so the session's task must be opened on it again;
    otherwise every tool call is a 409 "task not open" and, under
    ``fail_mode=closed``, a deny.
    """

    def test_a_resume_after_the_serve_exited_allows_the_next_benign_call(
        self, install: Install
    ) -> None:
        session_id = "c9c9c9c9-c9c9-49c9-89c9-c9c9c9c9c9c9"
        install.hook("SessionStart", session_id, source="startup")
        install.pre_tool_use(session_id, "toolu_before_exit_0001")
        install.post_tool_use(session_id, "toolu_before_exit_0001")
        install.reap()
        assert install.serve_pids() == [], "the session's serve did not exit"

        install.hook("SessionStart", session_id, source="resume")
        response = install.pre_tool_use(session_id, "toolu_after_resume_0001")

        assert _decision(response) not in ("deny", "ask"), (
            f"the first benign tool call after resuming a session whose serve had exited was blocked: {response}"
        )

    def test_a_resume_of_a_previous_version_session_file_allows_the_next_benign_call(
        self, install: Install
    ) -> None:
        session_id = "d0d0d0d0-d0d0-40d0-80d0-d0d0d0d0d0d0"
        sessions_dir = install.config_dir / "sessions"
        sessions_dir.mkdir(parents=True, exist_ok=True)
        session_file = sessions_dir / f"{session_id}.json"
        session_file.write_text(json.dumps(_old_format_session_file(session_id)), encoding="utf-8")
        os.chmod(session_file, 0o600)

        install.hook("SessionStart", session_id, source="resume")
        response = install.pre_tool_use(session_id, "toolu_after_upgrade_resume_0001")

        assert _decision(response) not in ("deny", "ask"), (
            f"the first benign tool call after resuming a previous-version session was blocked: {response}"
        )
