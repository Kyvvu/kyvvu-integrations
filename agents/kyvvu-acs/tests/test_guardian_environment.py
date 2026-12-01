# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Deployment settings reach the engine when the Guardian evaluates ACS hooks."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from kyvvu_engine import KyvvuRunner
from typer.testing import CliRunner

from kyvvu_acs.cli import app, build_guardian
from kyvvu_acs.settings import Settings

from tests._support import ACS_GUARDIAN_MANIFEST, assert_valid_response, make_request, post


@pytest.mark.parametrize("entrypoint", ["builder", "serve"])
def test_production_environment_reaches_hook_evaluation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, entrypoint: str,
) -> None:
    """KV_ENVIRONMENT=production is the EvalContext environment for a real hook."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("KV_ENVIRONMENT", "production")
    monkeypatch.delenv("KV_ACS_HMAC_SECRETS", raising=False)
    decisions: list[str] = []

    def drive_http(server_app: FastAPI, **_kwargs: Any) -> None:
        with TestClient(server_app) as client:
            body = post(client, make_request("steps/toolCallRequest", {
                "tool": {"name": "Read"}, "arguments": {"file_path": {"value": "README.md"}},
            }, session_id=str(uuid.uuid4())))
            assert_valid_response(body)
            assert "result" in body, body
            decisions.append(body["result"]["decision"])

    # Observe the public runner boundary while delegating every call to its real evaluator.
    with patch.object(KyvvuRunner, "evaluate", autospec=True, side_effect=KyvvuRunner.evaluate) as evaluate:
        if entrypoint == "builder":
            drive_http(build_guardian(Settings(
                policy_file=str(ACS_GUARDIAN_MANIFEST), allow_unsigned=True, log_root=tmp_path,
            )))
        else:
            monkeypatch.setattr("uvicorn.run", drive_http)
            invocation = CliRunner().invoke(app, ["serve",
                "--policy-file", str(ACS_GUARDIAN_MANIFEST), "--allow-unsigned",
            ])
            assert invocation.exit_code == 0, (invocation.output, invocation.exception)

    assert decisions == ["allow"]
    assert {call.args[2].environment for call in evaluate.call_args_list} == {"production"}
