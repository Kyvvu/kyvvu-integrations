"""A configured knob of the retired hook-side journal is ignored, out loud.

The hooks keep no journal any more: the engine in the session's ``kyvvu
serve`` owns policy sync, history and export. The knobs that only configured
the hook-side shadow -- ``policy_sync_interval_seconds``, ``flush_threshold``,
``flush_interval_seconds`` and ``enforcement_history_limit`` -- therefore do
nothing. An install whose ``config.json`` sets one of them to a value of its
own still loads, but the user is told, in one line naming the knob, that the
value is ignored: a setting that silently stops working is worse than one
that is refused.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import warnings
from pathlib import Path

import pytest

from kyvvu_claude.config import load

#: Each removed knob with a value no default ever had: what a user who tuned
#: the journal left in their ``config.json``.
_TUNED_KNOBS = {
    "policy_sync_interval_seconds": 30,
    "flush_threshold": 5,
    "flush_interval_seconds": 7,
    "enforcement_history_limit": 50,
}

#: A hook is spawned per tool call; one that hangs must fail at a bound.
_SUBPROCESS_SECONDS = 60


def _write_config(config_dir: Path, **extra: object) -> None:
    data: dict[str, object] = {
        "api_url": "http://127.0.0.1:9",
        "agent_id": "claude-code-testhost-tester",
        "agent_key": "claude-code-testhost-tester",
        "log_location": "none",
        "incident_location": "none",
        "enforce": False,
    }
    data.update(extra)
    (config_dir / "config.json").write_text(json.dumps(data), encoding="utf-8")


def _lines_naming(text: str, knob: str) -> list[str]:
    return [line for line in text.splitlines() if knob in line]


@pytest.mark.parametrize(("knob", "value"), sorted(_TUNED_KNOBS.items()))
def test_loading_a_config_that_tunes_a_removed_knob_says_it_is_ignored(
    tmp_config_dir: Path,
    capsys: pytest.CaptureFixture[str],
    knob: str,
    value: int,
) -> None:
    """Loading a ``config.json`` that sets a removed journal knob succeeds and
    tells the user -- as a warning or on stderr, in one line naming the knob
    -- that the value is ignored."""
    _write_config(tmp_config_dir, **{knob: value})

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cfg = load(config_dir=tmp_config_dir)

    assert cfg.agent_id == "claude-code-testhost-tester", (
        "a config naming a removed knob must still load"
    )
    told = [str(w.message) for w in caught if knob in str(w.message)]
    told += _lines_naming(capsys.readouterr().err, knob)
    assert told, (
        f"a config.json that sets {knob}={value} loaded without a word: the "
        "value is ignored now, and the user must be told so"
    )
    assert all("\n" not in message.strip() for message in told), (
        f"the notice about {knob} must be one line: {told}"
    )
    assert any("ignor" in message.lower() for message in told), (
        f"the notice must say the value is ignored: {told}"
    )


def test_a_hook_run_on_an_install_that_tuned_a_removed_knob_names_it_on_stderr(
    tmp_path: Path,
) -> None:
    """The hook console script Claude Code spawns, run on an install whose
    ``config.json`` sets ``enforcement_history_limit``, still answers and
    prints exactly one stderr line naming the ignored knob."""
    home = tmp_path / "home"
    config_dir = home / ".kyvvu" / "integrations" / "claude-code"
    config_dir.mkdir(parents=True)
    _write_config(config_dir, enforcement_history_limit=50)

    env = {**os.environ, "HOME": str(home), "XDG_RUNTIME_DIR": str(tmp_path / "run")}
    env.pop("PYTHONWARNINGS", None)
    event = {
        "hook_event_name": "PostToolUse",
        "session_id": "11111111-1111-4111-8111-111111111111",
        "cwd": str(tmp_path),
        "tool_name": "Read",
        "tool_input": {"file_path": "README.md"},
        "tool_use_id": "tool-use-knob",
        "tool_output": "ok",
    }
    result = subprocess.run(  # noqa: S603 - fixed interpreter and arguments; no shell
        [sys.executable, "-c", "import kyvvu_claude.hook_entry as h; h.main()"],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        timeout=_SUBPROCESS_SECONDS,
        env=env,
    )

    assert result.returncode == 0, (
        f"the hook failed on an install naming a removed knob "
        f"(exit {result.returncode}): {result.stderr}"
    )
    lines = _lines_naming(result.stderr, "enforcement_history_limit")
    assert len(lines) == 1, (
        f"the hook must name the ignored enforcement_history_limit in exactly "
        f"one stderr line; stderr was:\n{result.stderr}"
    )
