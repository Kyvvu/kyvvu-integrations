# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Bundled and generic baselines govern the tool hooks emitted by ACS shims."""

from __future__ import annotations

import os

import subprocess
import uuid
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kyvvu_engine import load_manifest_policies
from typer.testing import CliRunner

from kyvvu_acs.cli import app

from tests._support import TEST_MANIFEST, GuardianHooks, assert_valid_response, make_request, post

ROOT = Path(__file__).resolve().parents[3]


def _read(tool: str = "Read") -> dict[str, Any]:
    return {"tool": {"name": tool}, "arguments": {"file_path": {"value": "README.md"}}}


def _bash(command: str, tool: str = "Bash") -> dict[str, Any]:
    # The reference shim emits raw_command but no capability for ordinary Bash.
    return {
        "tool": {"name": tool}, "arguments": {"command": {"value": command}},
        "raw_command": command,
    }


def test_wheel_bundles_the_acs_guardian_manifest(tmp_path: Path) -> None:
    """The published wheel contains the ACS manifest, and the engine can load it."""
    built = subprocess.run(  # noqa: S603 - fixed build command, temporary output directory
        [os.environ.get("UV", "uv"), "build", "--package", "kyvvu-acs", "--wheel", "-o", str(tmp_path / "wheels")],  # noqa: S607
        cwd=ROOT, capture_output=True, text=True, check=False, timeout=180,
    )
    assert built.returncode == 0, built.stdout + built.stderr
    wheels = list((tmp_path / "wheels").glob("kyvvu_acs-*.whl"))
    assert len(wheels) == 1, wheels
    with ZipFile(wheels[0]) as archive:
        resource = "kyvvu_acs/manifests/acs-guardian.yaml"
        assert resource in archive.namelist(), "The installed ACS package needs its own Guardian manifest"
        manifest = tmp_path / "acs-guardian.yaml"
        manifest.write_bytes(archive.read(resource))

    assert load_manifest_policies(manifest)


def test_the_guardian_governs_shim_hooks(tmp_path: Path) -> None:
    hooks = GuardianHooks(TEST_MANIFEST, tmp_path / "logs")
    with hooks.client:
        assert hooks.post("steps/toolCallRequest", _read())["decision"] == "allow"
        assert hooks.post("steps/toolCallRequest", _bash("ls -la"))["decision"] == "allow"
        denied = hooks.post("steps/toolCallRequest", _bash("rm -rf /"))
    assert denied["decision"] == "deny", denied
    assert "No recursive delete of root" in {ref["policy_name"] for ref in denied["policy_references"]}


def test_baseline_cli_allows_safe_tools_and_denies_recursive_root_deletion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """--baseline selects ACS policies: Read and ls run, while rm -rf / is blocked."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KV_ACS_HMAC_SECRETS", raising=False)
    results: dict[str, dict[str, Any]] = {}

    def drive_http(server_app: FastAPI, **_kwargs: Any) -> None:
        with TestClient(server_app) as client:
            session_id = str(uuid.uuid4())
            for name, payload in (
                ("read", _read()), ("list", _bash("ls -la")), ("delete-root", _bash("rm -rf /")),
            ):
                body = post(client, make_request("steps/toolCallRequest", payload, session_id=session_id))
                assert_valid_response(body)
                assert "result" in body, body
                results[name] = body["result"]

    # Keep the real command, builder, Guardian and evaluator; replace only the socket server.
    monkeypatch.setattr("uvicorn.run", drive_http)
    invocation = CliRunner().invoke(app, ["serve", "--allow-unsigned"])
    assert invocation.exit_code == 0, (invocation.output, invocation.exception)
    assert {name: result["decision"] for name, result in results.items()} == {
        "read": "allow", "list": "allow", "delete-root": "deny",
    }, results
    denied = results["delete-root"]
    assert "kyvvu_block" in denied["reason_codes"], denied
    assert "No recursive delete of root" in {ref["policy_name"] for ref in denied["policy_references"]}


@pytest.mark.parametrize("tool,command,capability,decision", [
    ("Read", "", "", "allow"),
    ("read", "", "", "allow"),
    ("Bash", "ls", "", "allow"),
    ("bash", "ls", "", "allow"),
    ("Bash", "ls -la", "", "allow"),
    ("Bash", "ls -la ./src", "", "allow"),
    ("Bash", "ls", "process.execute", "allow"),
    ("Bash", "ls -la", "process.execute", "allow"),
    ("Bash", "ls; rm -rf /", "", "ask"),
    ("Bash", "ls && rm -rf /", "", "ask"),
    ("Bash", "ls | sh", "", "ask"),
    ("Bash", "ls > listing.txt", "", "ask"),
    ("Bash", "ls $(rm -rf /)", "", "ask"),
    ("Bash", "ls `rm -rf /`", "", "ask"),
    ("Bash", "ls\nrm -rf /", "", "ask"),
    ("Bash", "python -c 'print(1)'", "process.execute", "ask"),
])
def test_default_baseline_allows_declared_reads_and_gates_execution(
    tmp_path: Path, tool: str, command: str, capability: str, decision: str,
) -> None:
    """Declared reads and directory listings run immediately; other execution is gated."""
    policies = load_manifest_policies(str(Path(__file__).parent / "fixtures" / "tool-decisions.yaml"))
    assert len(policies) == 15
    manifest = tmp_path / "default-baseline.yaml"
    manifest.write_text(yaml.safe_dump({
        "name": "Default baseline", "version": "1.0.0", "policies": policies,
    }), encoding="utf-8")
    hooks = GuardianHooks(manifest, tmp_path / "logs", approver_capable=True)
    payload = _read(tool) if tool.lower() == "read" else _bash(command, tool)
    if capability:
        payload["capability"] = capability
    with hooks.client:
        result = hooks.post("steps/toolCallRequest", payload)
        undeclared = hooks.post("steps/toolCallRequest", {
            "tool": {"name": "UnregisteredReader"}, "arguments": {"file_path": {"value": "README.md"}},
            "capability": "filesystem.read",
        })
    assert result["decision"] == decision, result
    if decision == "ask":
        assert {ref["policy_name"] for ref in result["policy_references"]} == {
            "Code execution requires a preceding gate",
        }, result
    assert undeclared["decision"] == "deny", undeclared
    assert "Tool calls must be in the declared allowlist" in {
        ref["policy_name"] for ref in undeclared["policy_references"]
    }, undeclared
