"""Fixtures: a real Hermes Agent with the Kyvvu plugin installed by ``kyvvu-hermes setup``."""
from __future__ import annotations

import json
import os
import select
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests.hermes_env import EXPLICIT, HERMES_COMMITS, resolve_hermes_python

TESTS = Path(__file__).parent
PROBE_TEMPLATE = {
    "name": "probe", "format_version": 2, "rules": [
        {"id": "probe_exec", "match": {"tool_name": "probe_exec"}, "behavior": {
            "kind": "step.exec", "step_name": "probe_exec",
            "properties": {"command": {"$expr": "str(args.get('command', ''))"}}}},
        {"id": "probe_read", "match": {"tool_name": "probe_read"}, "behavior": {
            "kind": "step.resource", "verb": "GET", "step_name": "probe_read",
            "properties": {"data": {"classification": "secret"}}}},
        {"id": "probe_send", "match": {"tool_name": "probe_send"}, "behavior": {
            "kind": "step.message", "verb": "POST", "step_name": "probe_send",
            "properties": {"message": {"channel": "platform"}}}},
    ],
}


def pytest_configure(config: pytest.Config) -> None:
    # Unix socket paths are capped at about 104 bytes: keep temporary paths short.
    if config.option.basetemp is None:
        config.option.basetemp = Path("/tmp/kh")  # noqa: S108 - the default of macOS is too long


@pytest.fixture(scope="session", params=["installed"] if os.environ.get(EXPLICIT) else HERMES_COMMITS)
def hermes_python(request: pytest.FixtureRequest) -> str:
    """Each supported Hermes in turn, or only the one that KYVVU_HERMES_TEST_PYTHON names."""
    return resolve_hermes_python(request.param)


class Host:
    """One Hermes home with Kyvvu set up, and a real Hermes process on it."""

    def __init__(self, root: Path, hermes_python: str) -> None:
        self.root = root
        self.python = hermes_python
        self.home = root / "h"
        self.kyvvu = root / "k"
        self.trace = root / "trace.jsonl"
        self.probe_log = root / "probe.jsonl"
        self.control = root / "control.json"
        self.process: subprocess.Popen[str] | None = None
        self.env = {key: value for key, value in os.environ.items()
                    if not key.startswith(("KV_", "HERMES_", "KYVVU_"))}
        self.env.update(
            HERMES_HOME=str(self.home), KYVVU_HERMES_CONFIG_DIR=str(self.kyvvu), KYVVU_PROBE_LOG=str(self.probe_log),
            KYVVU_PROBE_CONTROL=str(self.control), HERMES_INTERACTIVE="1",
        )

    def kyvvu_hermes(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "kyvvu_hermes", *args], env=self.env, text=True, capture_output=True, check=check,
        )

    def setup(
        self, policies: list[dict[str, Any]] | None, *extra: str, hermes: dict[str, Any] | None = None, **config: Any,
    ) -> None:
        """Install Kyvvu with these policies; None takes the packaged Hermes Safety manifest."""
        from kyvvu_hermes.config import Config, save

        (self.home / "plugins").mkdir(parents=True, exist_ok=True)
        shutil.copytree(TESTS / "probe_plugin", self.home / "plugins" / "aprobe", dirs_exist_ok=True)
        (self.home / "config.yaml").write_text(yaml.safe_dump({"plugins": {"enabled": ["aprobe"]}, **(hermes or {})}))
        manifest = self.root / "manifest.yaml"
        manifest.write_text(yaml.safe_dump({"name": "Test policies", "version": "1.0.0", "policies": policies}))
        template = self.root / "template.yaml"
        template.write_text(yaml.safe_dump(PROBE_TEMPLATE, sort_keys=False))
        save(Config(log_location=str(self.trace), template_file=str(template), environment="development",
                    session_idle_seconds=600, **config), self.kyvvu)
        source = [] if policies is None else ["--manifest", str(manifest)]
        self.kyvvu_hermes("setup", "--local", *source, "--hermes-home", str(self.home),
                          "--fail-mode", "closed", *extra)

    def start(self, **env: str) -> list[str]:
        self.process = subprocess.Popen(
            [self.python, str(TESTS / "hermes_host.py")], env={**self.env, **env}, cwd=self.root, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=open(self.root / "host.err", "w"),
        )
        return list(self._read()["plugins"])

    def _read(self) -> dict[str, Any]:
        assert self.process is not None and self.process.stdout is not None
        while True:
            if not select.select([self.process.stdout], [], [], 90)[0]:
                raise TimeoutError("the Hermes host did not answer")
            line = self.process.stdout.readline()
            if not line:
                raise RuntimeError("the Hermes host exited: " + (self.root / "host.err").read_text()[-2000:])
            if line.startswith("{"):
                answer: dict[str, Any] = json.loads(line)
                return answer

    def send(self, **command: Any) -> dict[str, Any]:
        assert self.process is not None and self.process.stdin is not None
        self.process.stdin.write(json.dumps(command) + "\n")
        self.process.stdin.flush()
        return self._read()

    def call(self, tool: str, command: str, call: str = "call-1", **extra: Any) -> dict[str, Any]:
        return self.send(op="call", tool=tool, args={"command": command}, call=call, **extra)

    def agent(self, *plan: tuple[str, dict[str, Any]], toolsets: tuple[str, ...] = ("probe",), **extra: Any,
              ) -> dict[str, Any]:
        """Run a conversation through Hermes' agent loop in which the model makes these tool calls."""
        return self.send(op="agent", plan=plan, toolsets=toolsets, **extra)

    def log(self) -> str:
        path = self.kyvvu / "run" / "serve.log"
        return path.read_text() if path.exists() else ""

    def executed(self) -> list[dict[str, Any]]:
        if not self.probe_log.exists():
            return []
        return [json.loads(line) for line in self.probe_log.read_text().splitlines()]

    def steps(self) -> list[dict[str, Any]]:
        """The engine's trace, after the sidecar flushed it on stop."""
        self.kyvvu_hermes("stop")
        if not self.trace.exists():
            return []
        steps = []
        for line in self.trace.read_text().splitlines():
            record = json.loads(line)
            steps.extend(record.get("steps") or [record])
        return steps

    def close(self) -> None:
        if self.process is not None:
            self.process.kill()
            self.process.wait()
        self.kyvvu_hermes("stop", check=False)


@pytest.fixture
def host(hermes_python: str) -> Iterator[Host]:
    with tempfile.TemporaryDirectory(prefix="kh", dir="/tmp") as directory:
        instance = Host(Path(directory), hermes_python)
        try:
            yield instance
        finally:
            instance.close()
