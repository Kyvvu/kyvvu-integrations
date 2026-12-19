# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""ACS treats the same files as secrets as kyvvu-claude does.

A secret-file read is what arms the "after secret read" taint, so a file the
ACS mapper fails to classify can be read and then exfiltrated with no policy
noticing. kyvvu-claude's definition covers ``.env`` and ``.env.<name>`` (not
the ``.example`` / ``.sample`` / ``.template`` ones), ``.pem``, ``.key``,
``.p12``, ``.pfx``, ``.secret``, ``.credentials``, ``.pgpass``, ``.netrc``,
``.aws/credentials`` and ``.ssh/id_*`` (not ``*.pub``). Reading any of them
under ACS must be classified, and taint, exactly as it does under Claude hooks.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from kyvvu_acs.acs.decider import Hook
from kyvvu_acs.mapping import to_behavior
from tests._support import ACS_GUARDIAN_MANIFEST, GuardianHooks, tool_call_request

SECRET_PATHS = [
    "/p/.env",
    "/p/.env.local",
    "/p/.env.development.local",
    "/p/.env.production",
    "/c/b.p12",
    "/c/b.pfx",
    "/k/id.pem",
    "/s/api.key",
    "/x/.netrc",
    "/h/.pgpass",
    "/h/.aws/credentials",
    "/h/.ssh/id_rsa",
    "/h/.ssh/id_ed25519",
]

NOT_SECRET_PATHS = [
    "/p/README.md",
    "/p/.env.example",
    "/p/.env.sample",
    "/p/.env.template",
    "/h/.ssh/id_rsa.pub",
    "/h/.ssh/known_hosts",
    "/h/.aws/config",
]


def _read_hook(path: str) -> Hook:
    return Hook(
        method="steps/toolCallRequest", session_id="s", agent_id="a", request_id="r1",
        timestamp="2026-01-01T00:00:00Z",
        payload={"tool": {"name": "Read"}, "capability": "filesystem.read",
                 "arguments": {"path": {"value": path}}},
    )


def _classification(path: str) -> Any:
    behavior = to_behavior(_read_hook(path), task_id="t", seq=1)
    return behavior.properties.get("data", {}).get("classification")


@pytest.mark.parametrize("path", SECRET_PATHS)
def test_reading_a_secret_file_is_classified_secret(path: str) -> None:
    assert _classification(path) == "secret", f"{path} read under ACS was not classified secret"


@pytest.mark.parametrize("path", NOT_SECRET_PATHS)
def test_reading_a_non_secret_file_is_not_classified(path: str) -> None:
    assert _classification(path) is None, f"{path} read under ACS was classified secret"


@pytest.fixture
def guardian(tmp_path: Path) -> Iterator[GuardianHooks]:
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path, approver_capable=True)
    with hooks.client:
        yield hooks


@pytest.mark.parametrize(
    "path", ["/p/.env.local", "/h/.ssh/id_rsa", "/h/.aws/credentials", "/c/b.p12", "/c/b.pfx"],
)
def test_reading_a_secret_file_taints_later_exec(guardian: GuardianHooks, path: str) -> None:
    request_id = str(uuid.uuid4())
    read = guardian.post(
        "steps/toolCallRequest",
        {"tool": {"name": "Read"}, "arguments": {"file_path": {"value": path}}},
        request_id=request_id,
    )
    assert read["decision"] == "allow", read
    settled = guardian.post("steps/toolCallResult", {
        "tool": {"name": "Read"}, "request_id_ref": request_id,
        "exit_status": "success", "outputs": [{"value": "synthetic secret file contents"}],
    })
    assert settled["decision"] == "allow", settled

    result = guardian.post("steps/toolCallRequest", tool_call_request("python deploy.py"))
    assert result["decision"] == "deny", f"exec after reading {path} was not blocked: {result}"
    assert any(
        ref["policy_name"] == "No exec after secret read" for ref in result["policy_references"]
    ), result


def test_reading_a_template_env_file_does_not_taint(guardian: GuardianHooks) -> None:
    read = guardian.post(
        "steps/toolCallRequest",
        {"tool": {"name": "Read"}, "arguments": {"file_path": {"value": "/p/.env.example"}}},
    )
    assert read["decision"] == "allow", read
    result = guardian.post("steps/toolCallRequest", tool_call_request("python build.py"))
    assert result["decision"] == "allow", result
