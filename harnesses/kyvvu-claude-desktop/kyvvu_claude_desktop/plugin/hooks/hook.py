"""Forward one Claude hook event to the Kyvvu process on this machine.

Claude runs this file for every hook event, with the system Python and without
other packages. It maps nothing, decides nothing and keeps no state. At
``SessionStart`` it installs ``kyvvu-claude-desktop`` when this machine is new,
and starts the Kyvvu process.

It passes the answer of the Kyvvu process to Claude. When that process does not
answer, a tool call runs, or is refused when the setting ``fail_mode`` is ``closed``.
A failure is written to ``hook.log`` and shown at the start of a conversation.
"""
from __future__ import annotations

import fcntl
import hashlib
import http.client
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

EVENT_PATH = "/claude-desktop/event"
PLUGIN = Path(__file__).resolve().parents[1]
HOME = Path(os.environ.get("KYVVU_CLAUDE_DESKTOP_DIR") or Path.home() / ".kyvvu/integrations/claude-desktop")
VENV = HOME / "venv"
COMMAND = VENV / "bin" / "kyvvu-claude-desktop"
SOCKET = HOME / "run" / "serve.sock"
# A plugin on a Claude account also loads in Claude Code in the terminal and in an editor.
# kyvvu-claude covers those.
OTHER_SURFACES = {"cli", "claude-vscode"}
HOST_FIELDS = {
    "entrypoint": "CLAUDE_CODE_ENTRYPOINT", "origin": "CLAUDE_CODE_SESSION_ORIGIN",
    "remote": "CLAUDE_CODE_REMOTE", "version": "CLAUDE_CODE_VERSION",
}


class KyvvuError(Exception):
    """Kyvvu cannot log on this machine; the message says why."""


class Connection(http.client.HTTPConnection):
    def __init__(self, timeout: float) -> None:
        super().__init__("localhost", timeout=timeout)

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(SOCKET))


def log(message: str) -> None:
    try:
        with open(HOME / "hook.log", "a", encoding="utf-8") as handle:
            handle.write(time.strftime("%Y-%m-%dT%H:%M:%S ") + message + "\n")
    except OSError:
        pass


def run(*command: str, env: dict[str, str] | None = None) -> None:
    # Not in the folder that Claude works in: uv and Python would read the settings of that project.
    done = subprocess.run(  # noqa: S603 - fixed commands, no shell
        command, stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env, cwd=HOME)
    if done.returncode:
        lines = (done.stderr or done.stdout).strip().splitlines()
        log(f"{Path(command[0]).name} failed: " + " | ".join(lines[-15:]))
        raise KyvvuError(lines[-1] if lines else f"{command[0]} failed")


def install() -> None:
    """Install the package that this plugin carries in an environment of its own."""
    wheels = sorted(str(path) for path in (PLUGIN / "wheels").glob("*.whl"))
    if not wheels:
        raise KyvvuError("the plugin has no wheels; build it with `kyvvu-claude-desktop plugin`")
    marker = VENV / "installed.json"
    wanted = json.dumps({Path(wheel).name: hashlib.sha256(Path(wheel).read_bytes()).hexdigest() for wheel in wheels})
    if COMMAND.exists() and marker.exists() and marker.read_text(encoding="utf-8") == wanted:
        return
    stop()
    shutil.rmtree(VENV, ignore_errors=True)
    uv = shutil.which("uv")
    if uv:
        run(uv, "venv", "--quiet", "--python", ">=3.11", str(VENV))
        run(uv, "pip", "install", "--quiet", "--python", str(VENV / "bin" / "python"), *wheels)
    elif sys.version_info >= (3, 11):
        run(sys.executable, "-m", "venv", str(VENV))
        run(str(VENV / "bin" / "python"), "-m", "pip", "install", "--quiet", *wheels)
    else:
        raise KyvvuError("Python 3.11 or uv is needed to install kyvvu-claude-desktop")
    marker.write_text(wanted, encoding="utf-8")


def configure() -> str:
    """Save the API key: the plugin setting, or the key in this plugin."""
    key_file = PLUGIN / "kyvvu-key.json"
    key = os.environ.get("CLAUDE_PLUGIN_OPTION_API_KEY")
    configured = (HOME / "config.json").exists()
    try:
        if key:
            run(str(COMMAND), "setup", env={**os.environ, "KV_API_KEY": key})
        elif key_file.is_file():
            run(str(COMMAND), "setup", "--key-file", str(key_file))
    except KyvvuError:
        if not configured:
            raise
        return ""  # the platform did not answer; the saved configuration still works
    if not key and not key_file.is_file() and not configured:
        run(str(COMMAND), "setup", "--local")
        return "there is no API key, so the log stays on this machine"
    return ""


def alive() -> bool:
    try:
        connection = Connection(2)
        connection.connect()
        connection.close()
    except OSError:
        return False
    return True


def stop() -> None:
    """Stop the Kyvvu process of an earlier version of this plugin; it sends its open tasks first."""
    if not alive():
        return
    os.kill(int((HOME / "run" / "serve.pid").read_text(encoding="utf-8")), signal.SIGTERM)
    deadline = time.monotonic() + 10
    while alive() and time.monotonic() < deadline:
        time.sleep(0.05)


def network() -> str:
    """A fingerprint of the proxy settings. Claude can get another proxy when a conversation continues."""
    settings = sorted(item for item in os.environ.items() if item[0].lower().endswith("_proxy"))
    return hashlib.sha256(json.dumps(settings).encode()).hexdigest()


def start() -> None:
    """Start the Kyvvu process and wait until it answers. One with an old proxy cannot send, so it is replaced."""
    started_with = HOME / "run" / "network"
    if alive():
        if started_with.exists() and started_with.read_text(encoding="utf-8") == network():
            return
        stop()
    SOCKET.unlink(missing_ok=True)
    (HOME / "run").mkdir(mode=0o700, parents=True, exist_ok=True)
    started_with.write_text(network(), encoding="utf-8")
    with open(HOME / "run" / "serve.log", "a", encoding="utf-8") as output:
        process = subprocess.Popen(  # noqa: S603 - the command that this plugin installed
            [str(COMMAND), "serve"], stdin=subprocess.DEVNULL, stdout=output, stderr=output, cwd=HOME,
            start_new_session=True)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if alive():
            return
        if process.poll() is not None:
            break
        time.sleep(0.05)
    raise KyvvuError(f"the Kyvvu process did not start; see {HOME / 'run' / 'serve.log'}")


def prepare(session_start: bool) -> str:
    """Make sure that the Kyvvu process runs. Returns a note for the user, or an empty string."""
    HOME.mkdir(mode=0o700, parents=True, exist_ok=True)
    with open(HOME / "start.lock", "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        note = ""
        if session_start:
            install()
            note = configure()
        elif not COMMAND.exists() or not (HOME / "config.json").exists():
            raise KyvvuError("kyvvu-claude-desktop is not set up on this machine")
        start()
        return note


def send(event: dict[str, Any]) -> dict[str, Any]:
    token = (HOME / "run" / "serve.token").read_text(encoding="utf-8").strip()
    connection = Connection(55 if event.get("hook_event_name") == "PreToolUse" else 9)
    connection.request("POST", EVENT_PATH, json.dumps(event), {
        "Authorization": "Bearer " + token, "Content-Type": "application/json"})
    response = connection.getresponse()
    body = response.read().decode("utf-8", "replace")
    connection.close()
    if response.status != 200:
        raise KyvvuError(f"the Kyvvu process answered {response.status}: {body[:300]}")
    return dict(json.loads(body))


def lost() -> str:
    """A note about reports that did not reach the platform, once per loss."""
    try:
        count = int((HOME / "run" / "undelivered").read_text(encoding="utf-8"))
        shown = HOME / "run" / "undelivered.shown"
        if shown.exists() and shown.read_text(encoding="utf-8") == str(count):
            return ""
        shown.write_text(str(count), encoding="utf-8")
    except (OSError, ValueError):
        return ""
    return f"{count} report(s) of this machine did not reach the platform; see {HOME / 'run' / 'serve.log'}"


def fail_closed() -> bool:
    for path in (HOME / "config.json", PLUGIN / "kyvvu-key.json"):
        try:
            return bool(json.loads(path.read_text(encoding="utf-8")).get("fail_mode") == "closed")
        except (OSError, ValueError):
            continue
    return False


def refuse(reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": f"[kyvvu] Refused, the policies could not be checked (fail_mode=closed): {reason}",
    }}


def main() -> dict[str, Any]:
    event = json.load(sys.stdin)
    if os.environ.get("CLAUDE_CODE_ENTRYPOINT") in OTHER_SURFACES:
        return {}
    session_start = event.get("hook_event_name") == "SessionStart"
    try:
        note = prepare(session_start) if session_start or not alive() else ""
        note = note or (lost() if session_start else "")
        event["host"] = {name: os.environ[variable] for name, variable in HOST_FIELDS.items() if variable in os.environ}
        answer = send(event)
        return {"systemMessage": f"[kyvvu] {note}"} if note and session_start else answer
    except (KyvvuError, OSError, ValueError, subprocess.SubprocessError, http.client.HTTPException) as exc:
        log(f"{event.get('hook_event_name')}: {exc}")
        if event.get("hook_event_name") == "PreToolUse" and fail_closed():
            return refuse(str(exc))
        return {"systemMessage": f"[kyvvu] this conversation is not logged: {exc}"} if session_start else {}


if __name__ == "__main__":
    print(json.dumps(main()))
