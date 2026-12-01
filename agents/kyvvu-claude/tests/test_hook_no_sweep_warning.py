# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""A hook process does not print the "Task sweep disabled" warning (#798).

Every hook invocation is its own short-lived process, so ``build_runner``
turns the engine's background sweeper off on purpose. The engine used to warn
about that on every call, putting a line about unbounded task memory on stderr
of every tool call and of ``kyvvu-claude status``. Only a subprocess shows
what the user sees: the warning reaches stderr through ``logging``'s
last-resort handler.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from kyvvu_claude import config, evaluation, policy_cache

_HOOK = "from kyvvu_claude.cli import app; app(['hook'])"


def test_pre_tool_use_hook_stderr_has_no_sweep_warning(tmp_path: Path) -> None:
    config_dir = tmp_path / ".kyvvu-claude"
    config_dir.mkdir()
    config.save(
        config.Config(
            api_url="http://127.0.0.1:9",
            api_key="KvKey-test-123",
            agent_id="agent-test-id",
            enforce=True,
            log_location="none",
            incident_location="none",
            environment="development",
        ),
        config_dir=config_dir,
    )
    policy_cache.write([], config_dir)
    event = {
        "hook_event_name": "PreToolUse",
        "session_id": "sweep-warning-session",
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/main.py"},
    }
    env = {k: v for k, v in os.environ.items() if not k.startswith("KV_")}
    env["HOME"] = str(tmp_path)
    proc = subprocess.run(  # noqa: S603 - test invokes a fixed local command with no shell
        [sys.executable, "-c", _HOOK],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=60,
        env=env,
        check=True,
    )
    assert "Task sweep disabled" not in proc.stderr


def test_make_runner_marks_the_sweep_choice_explicit(tmp_path: Path) -> None:
    """The runner records ``sweep_enabled`` as deliberate, which is what mutes it."""
    cfg = config.Config(
        api_url="http://127.0.0.1:9",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        environment="development",
    )
    runner = evaluation.build_runner(cfg, tmp_path)
    assert runner._settings.sweep_enabled is False
    assert "sweep_enabled" in runner._settings.explicit_fields
