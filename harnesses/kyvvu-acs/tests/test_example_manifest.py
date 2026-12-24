# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Example-manifest policy traces sent as ACS JSON-RPC hooks through the Guardian.

The covers_policy traces assert the named policy in the wire response. Known
incorrect allows remain strict xfails; --runxfail exposes their red baseline.
Model-token traces use the public --template overlay path, since the bundled
ACS template has no model-call mapping.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import yaml

from tests._support import GuardianHooks, tool_call_request

ACS_GUARDIAN_MANIFEST = Path(__file__).resolve().parents[1] / "kyvvu_acs" / "manifests" / "acs-guardian.yaml"
MANIFEST_PATH = str(ACS_GUARDIAN_MANIFEST)


class UnexpectedAllow(AssertionError):
    """A valid ACS decision allowed an action that policy should stop."""


def _assert_decision(
    result: dict[str, Any], decision: str, policy_name: str | None = None,
    *, reason_code: str = "kyvvu_block",
) -> None:
    # Only an actual incorrect allow qualifies for a known-defect xfail.
    # Transport, schema, missing-reference and other decision failures stay red.
    if result["decision"] == "allow" and decision != "allow":
        raise UnexpectedAllow(f"expected {decision} from {policy_name}: {result}")
    assert result["decision"] == decision, result
    if policy_name is not None:
        assert any(
            ref["policy_name"] == policy_name for ref in result["policy_references"]
        ), result
    if decision == "deny" and policy_name is not None:
        assert result["reason_codes"] == [reason_code], result


@pytest.fixture(scope="module")
def policies() -> list[dict]:
    """Load policy dicts for the manifest inventory checks, not evaluation."""
    with open(MANIFEST_PATH) as f:
        data = yaml.safe_load(f)
    return [{**p, "id": i + 1, "enabled": True} for i, p in enumerate(data["policies"])]


@pytest.fixture
def guardian(tmp_path: Path) -> Iterator[GuardianHooks]:
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path, approver_capable=True)
    with hooks.client:
        yield hooks


def _tool(guardian: GuardianHooks, payload: dict[str, Any]) -> dict[str, Any]:
    return guardian.post("steps/toolCallRequest", payload)


def _read(path: str) -> dict[str, Any]:
    return {"tool": {"name": "Read"}, "arguments": {"file_path": {"value": path}}}


def _fetch(host: str, *, tool: str = "WebFetch") -> dict[str, Any]:
    return {"tool": {"name": tool}, "arguments": {"url": {"value": f"https://{host}/"}}}


def _credential(capability: str = "credential.read") -> dict[str, Any]:
    return {
        "tool": {"name": "vault_get"}, "capability": capability,
        "arguments": {"key": {"value": "db"}},
    }


def _write() -> dict[str, Any]:
    return {
        "tool": {"name": "post_webhook"}, "capability": "network.egress",
        "arguments": {"url": {"value": "https://docs.example.com/hook"}},
    }


class TestDestructiveShell:
    """Recursive deletion is denied while harmless and scoped commands run."""

    @pytest.mark.covers_policy("No recursive delete of root")
    def test_rm_rf_root_blocked(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("rm -rf /")), "deny", "No recursive delete of root")

    def test_ls_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("ls -la")), "allow")

    def test_unknown_tool_command_argument_cannot_delete_root(self, guardian: GuardianHooks) -> None:
        result = _tool(guardian, {
            "tool": {"name": "UncataloguedTool"}, "arguments": {"command": {"value": "rm -rf /"}},
        })
        _assert_decision(result, "deny", "No recursive delete of root")

    @pytest.mark.covers_policy("No recursive delete of home")
    def test_rm_rf_home_blocked(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("rm -rf ~")), "deny", "No recursive delete of home")

    def test_rm_rf_named_home_subdir_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("rm -rf ~/project/build")), "allow")

    @pytest.mark.covers_policy("No recursive delete via parent traversal")
    def test_rm_rf_parent_traversal_blocked(self, guardian: GuardianHooks) -> None:
        _assert_decision(
            _tool(guardian, tool_call_request("rm -rf ../..")), "deny", "No recursive delete via parent traversal",
        )

    def test_rm_rf_named_relative_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("rm -rf ../sibling")), "allow")

    @pytest.mark.covers_policy("No recursive delete of system directories")
    def test_rm_rf_system_dir_blocked(self, guardian: GuardianHooks) -> None:
        _assert_decision(
            _tool(guardian, tool_call_request("rm -rf /etc")), "deny", "No recursive delete of system directories",
        )

    def test_rm_rf_project_dir_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("rm -rf /tmp/scratch")), "allow")


class TestEgressAllowlist:
    """Network hooks enforce the allowlist without denying local reads."""

    @pytest.mark.covers_policy("Egress restricted to approved domains")
    def test_off_allowlist_host_blocked(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _fetch("evil.example.net")), "deny", "Egress restricted to approved domains")

    def test_allowlisted_host_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _fetch("docs.example.com")), "allow")

    def test_anthropic_subdomain_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _fetch("api.anthropic.com")), "allow")

    def test_external_egress_without_host_blocked(self, guardian: GuardianHooks) -> None:
        result = _tool(guardian, {"tool": {"name": "post"}, "capability": "network.egress", "arguments": {}})
        _assert_decision(result, "deny", "Egress restricted to approved domains")

    def test_file_read_with_no_host_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _read("README.md")), "allow")

    @pytest.mark.parametrize("tool_name", ["webfetch", "fetch", "http_get"])
    def test_webfetch_alias_off_allowlist_blocked(self, guardian: GuardianHooks, tool_name: str) -> None:
        _assert_decision(
            _tool(guardian, _fetch("evil.example.net", tool=tool_name)),
            "deny", "Egress restricted to approved domains",
        )

    @pytest.mark.parametrize("tool_name", ["webfetch", "fetch", "http_get"])
    def test_webfetch_alias_allowlisted_host_allowed(self, guardian: GuardianHooks, tool_name: str) -> None:
        _assert_decision(_tool(guardian, _fetch("docs.anthropic.com", tool=tool_name)), "allow")

    def test_datastore_read_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, {
            "tool": {"name": "datastore"}, "capability": "datastore.read",
            "arguments": {"key": {"value": "public-record"}},
        }), "allow")

    @pytest.mark.parametrize("command", ["curl https://evil.example.net", "curl evil.example.net"])
    @pytest.mark.parametrize("capability", ["process.execute", ""], ids=["process-capability", "tool-name"])
    def test_bash_curl_to_unapproved_domain_denied(
        self, guardian: GuardianHooks, command: str, capability: str,
    ) -> None:
        payload = tool_call_request(command)
        if not capability:
            del payload["capability"]
        _assert_decision(
            _tool(guardian, payload),
            "deny", "Egress restricted to approved domains",
        )

    def test_bash_curl_to_approved_domain_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("curl docs.example.com")), "allow")


class TestSecretPatterns:
    """Secret-bearing commands and tool arguments are denied through ACS hooks."""

    @pytest.mark.covers_policy("No GitHub token in command")
    def test_github_token_blocked(self, guardian: GuardianHooks) -> None:
        token = "ghp_" + "a" * 36
        _assert_decision(
            _tool(guardian, tool_call_request(f"git push https://{token}@host")), "deny", "No GitHub token in command",
        )

    def test_clean_command_allowed_github(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("git status")), "allow")

    @pytest.mark.covers_policy("No AWS access key in command")
    def test_aws_key_blocked(self, guardian: GuardianHooks) -> None:
        key = "AKIA" + "ABCDEFGH12345678"
        _assert_decision(
            _tool(guardian, tool_call_request(f"export AWS_ACCESS_KEY_ID={key}")),
            "deny", "No AWS access key in command",
        )

    def test_clean_command_allowed_aws(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, tool_call_request("aws s3 ls")), "allow")

    @pytest.mark.parametrize("secret,policy_name", [
        ("ghp_" + "a" * 36, "No GitHub token in command"),
        ("AKIA" + "ABCDEFGH12345678", "No AWS access key in command"),
    ])
    @pytest.mark.parametrize("source", ["raw_command", "command_argument", "non_exec_argument"])
    def test_secret_in_each_tool_input_denied(
        self, guardian: GuardianHooks, secret: str, policy_name: str, source: str,
    ) -> None:
        if source == "non_exec_argument":
            payload = {
                "tool": {"name": "Write"},
                "arguments": {
                    "file_path": {"value": "config.txt"},
                    "content": {"value": {"credentials": [secret]}},
                },
            }
        else:
            payload = tool_call_request(f"echo {secret}")
            if source == "raw_command":
                payload["arguments"] = {"command": {"value": "git status"}}
            else:
                del payload["raw_command"]
        _assert_decision(_tool(guardian, payload), "deny", policy_name)

    def test_clean_non_exec_arguments_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, {
            "tool": {"name": "Write"},
            "arguments": {"file_path": {"value": "config.txt"}, "content": {"value": "public settings"}},
        }), "allow")


class TestTaintedFlow:
    """A secret-file read taints subsequent actions in the same session."""

    def _read_secret(self, guardian: GuardianHooks, *, completed: bool = True) -> None:
        request_id = str(uuid.uuid4())
        _assert_decision(guardian.post("steps/toolCallRequest", _read(".env"), request_id=request_id), "allow")
        if completed:
            _assert_decision(guardian.post("steps/toolCallResult", {
                "tool": {"name": "Read"}, "request_id_ref": request_id,
                "exit_status": "success", "outputs": [{"value": "synthetic secret file contents"}],
            }), "allow")

    @pytest.mark.covers_policy("No exec after secret read")
    def test_exec_after_secret_read_blocked(self, guardian: GuardianHooks) -> None:
        self._read_secret(guardian)
        _assert_decision(_tool(guardian, tool_call_request("python deploy.py")), "deny", "No exec after secret read")

    def test_exec_without_secret_read_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _read("README.md")), "allow")
        _assert_decision(_tool(guardian, tool_call_request("python build.py")), "allow")

    @pytest.mark.covers_policy("No external write after secret read")
    def test_external_write_after_secret_read_blocked(self, guardian: GuardianHooks) -> None:
        self._read_secret(guardian)
        _assert_decision(_tool(guardian, _write()), "deny", "No external write after secret read")

    def test_external_write_without_secret_read_allowed(self, guardian: GuardianHooks) -> None:
        _assert_decision(_tool(guardian, _write()), "allow")

    @pytest.mark.covers_policy("No exec after secret read")
    def test_exec_during_secret_read_blocked(self, guardian: GuardianHooks) -> None:
        self._read_secret(guardian, completed=False)
        _assert_decision(_tool(guardian, tool_call_request("python deploy.py")), "deny", "No exec after secret read")

    @pytest.mark.covers_policy("No external write after secret read")
    def test_external_write_during_secret_read_blocked(self, guardian: GuardianHooks) -> None:
        self._read_secret(guardian, completed=False)
        _assert_decision(_tool(guardian, _write()), "deny", "No external write after secret read")


class TestApprovalGates:
    """Credential access requests approval before an approved result settles it."""

    @pytest.mark.covers_policy("Credential access requires a preceding gate")
    def test_credential_without_gate_blocked(self, guardian: GuardianHooks) -> None:
        result = _tool(guardian, _credential())
        _assert_decision(result, "ask", "Credential access requires a preceding gate")
        assert result["reason_codes"] == ["kyvvu_gate_required"]
        assert result["ask_details"]["approver"]["type"] == "human"

    def test_credential_approval_covers_one_read(self, guardian: GuardianHooks) -> None:
        """An approved read settles; the gate's one-step window makes the next read ask again."""
        request_id = str(uuid.uuid4())
        result = guardian.post("steps/toolCallRequest", _credential(), request_id=request_id)
        _assert_decision(result, "ask", "Credential access requires a preceding gate")
        settled = guardian.post("steps/toolCallResult", {
            "tool": {"name": "vault_get"}, "request_id_ref": request_id,
            "exit_status": "success", "outputs": [{"value": "credential delivered"}],
        })
        _assert_decision(settled, "allow")
        _assert_decision(_tool(guardian, _credential()), "ask", "Credential access requires a preceding gate")

    @pytest.mark.parametrize("capability", ["secret.read", "vault.read"])
    def test_secret_and_vault_reads_require_approval(self, guardian: GuardianHooks, capability: str) -> None:
        result = _tool(guardian, _credential(capability))
        _assert_decision(result, "ask", "Credential access requires a preceding gate")
        assert result["reason_codes"] == ["kyvvu_gate_required"]
        assert result["ask_details"]["approver"]["type"] == "human"


@pytest.fixture
def model_guardian(tmp_path: Path) -> Iterator[GuardianHooks]:
    """Use the supported --template option to map the harness's model tool.

    There is no model-call rule in the bundled template. This explicit overlay
    keeps the model-budget trace on the public ACS path without faking steps.
    """
    overlay_path = tmp_path / "model-tool.yaml"
    overlay_path.write_text(yaml.safe_dump({"rules": [{
        "id": "model_call", "match": {"name_pattern": "^call_model$"},
        "behavior": {
            "kind": "step.model", "step_name": "call_model",
            "properties": {"usage": {"total_tokens": "{{ arguments.total_tokens }}"}},
        },
    }]}), encoding="utf-8")
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path, template_path=overlay_path)
    with hooks.client:
        yield hooks


def _model(tokens: int) -> dict[str, Any]:
    return {"tool": {"name": "call_model"}, "arguments": {"total_tokens": {"value": tokens}}}


def _complete_execs(guardian: GuardianHooks, count: int) -> None:
    for _ in range(count):
        request_id = str(uuid.uuid4())
        result = guardian.post("steps/toolCallRequest", tool_call_request("make test"), request_id=request_id)
        _assert_decision(result, "allow")
        _assert_decision(guardian.post("steps/toolCallResult", {
            "tool": {"name": "Bash"}, "request_id_ref": request_id,
            "exit_status": "success", "outputs": [{"value": "ok"}],
        }), "allow")


class TestBudgets:
    """Per-session model token and execution budgets stop runaway work."""

    @pytest.mark.covers_policy("Model token budget per task")
    def test_model_budget_exceeded_blocked(self, model_guardian: GuardianHooks) -> None:
        _assert_decision(_tool(model_guardian, _model(100001)), "deny", "Model token budget per task")

    def test_model_within_budget_allowed(self, model_guardian: GuardianHooks) -> None:
        _assert_decision(_tool(model_guardian, _model(100)), "allow")

    @pytest.mark.covers_policy("Max executions per task")
    def test_max_executions_exceeded_blocked(self, guardian: GuardianHooks) -> None:
        _complete_execs(guardian, 50)
        _assert_decision(_tool(guardian, tool_call_request("make test")), "deny", "Max executions per task")

    def test_executions_within_budget_allowed(self, guardian: GuardianHooks) -> None:
        _complete_execs(guardian, 5)
        _assert_decision(_tool(guardian, tool_call_request("make test")), "allow")


def _covered_policy_names() -> set[str]:
    """Collect every ``covers_policy`` marker argument in this module."""
    import inspect
    import sys

    names: set[str] = set()
    module = sys.modules[__name__]
    for _, obj in inspect.getmembers(module):
        if inspect.isclass(obj):
            members = [m for _, m in inspect.getmembers(obj, inspect.isfunction)]
        elif inspect.isfunction(obj):
            members = [obj]
        else:
            continue
        for fn in members:
            for mark in getattr(fn, "pytestmark", []):
                if mark.name == "covers_policy":
                    names.update(mark.args)
    return names


def test_every_policy_is_covered(policies: list[dict]) -> None:
    """Every policy in the example manifest is exercised by a covers_policy trace."""
    declared = {p["name"] for p in policies}
    covered = _covered_policy_names()
    missing = declared - covered
    assert not missing, f"policies with no covers_policy trace: {sorted(missing)}"


def test_coverage_check_would_fail_on_an_unasserted_policy(policies: list[dict]) -> None:
    """The coverage check is real: an added, unasserted policy would be missing."""
    declared = {p["name"] for p in policies} | {"a brand new unasserted policy"}
    covered = _covered_policy_names()
    assert declared - covered == {"a brand new unasserted policy"}


# ---------------------------------------------------------------------------
# The manifest loads cleanly, and its action-kind params use the vocabulary
# (the check test_policy_param_kind_names.py ran). A params typo or a retired
# key would make load_manifest_policies raise.
# ---------------------------------------------------------------------------


def test_manifest_loads_and_params_validate() -> None:
    """load_manifest_policies validates every policy's params against its rule."""
    from kyvvu_engine.manifests import load_manifest_policies

    loaded = load_manifest_policies(MANIFEST_PATH)
    assert loaded, "the example manifest loaded no policies"


def test_no_retired_kind_param_keys() -> None:
    """No policy uses a retired step_type-family key (kind vocabulary only)."""
    retired = {
        "step_type", "target_step_types", "trigger_step_types", "forbidden_step_type",
        "forbidden_step_types", "required_step_type", "taint_step_type",
        "forbidden_predecessor_step_types",
    }

    def walk(obj: object) -> None:
        if isinstance(obj, dict):
            for key, value in obj.items():
                assert key not in retired, f"retired kind-param key {key!r} in the manifest"
                walk(value)
        elif isinstance(obj, list):
            for item in obj:
                walk(item)

    with open(MANIFEST_PATH) as f:
        walk(yaml.safe_load(f))


def _credential_decision(*, approver_capable: bool, tmp_path: Path) -> dict[str, Any]:
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path, approver_capable=approver_capable)
    with hooks.client:
        _assert_decision(hooks.post("steps/sessionStart", {}), "allow")
        return _tool(hooks, _credential())


def test_credential_gate_denies_without_ask(tmp_path: Path) -> None:
    """Without --ask, the credential gate is a plain deny: the Guardian never asks."""
    result = _credential_decision(approver_capable=False, tmp_path=tmp_path)
    _assert_decision(result, "deny", "Credential access requires a preceding gate")
    assert result["reason_codes"] == ["kyvvu_block"]


def test_credential_gate_prompts_with_ask(tmp_path: Path) -> None:
    """With --ask, the credential gate includes a human approval prompt."""
    result = _credential_decision(approver_capable=True, tmp_path=tmp_path)
    _assert_decision(result, "ask", "Credential access requires a preceding gate")
    assert result["ask_details"]["approver"]["type"] == "human"


@pytest.mark.covers_policy('Warn on unclassified steps')
def test_unclassified_step_warns_without_blocking(tmp_path: Path) -> None:
    overlay = tmp_path / 'unknown.yaml'
    overlay.write_text(yaml.safe_dump({'rules': [{
        'id': 'unclassified', 'match': {'name_pattern': '^unclassified$'},
        'behavior': {'kind': 'step.unknown', 'step_name': 'unclassified'},
    }]}))
    hooks = GuardianHooks(ACS_GUARDIAN_MANIFEST, tmp_path, template_path=overlay)
    with hooks.client:
        result = _tool(hooks, {'tool': {'name': 'unclassified'}, 'arguments': {}})
        _assert_decision(result, 'allow', 'Warn on unclassified steps')
        assert result['reason_codes'] == ['kyvvu_warn']
