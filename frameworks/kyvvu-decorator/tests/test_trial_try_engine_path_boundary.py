# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Trial path warnings use the public engine API."""

from __future__ import annotations

import ast
from datetime import datetime, timezone
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest
import typer
from kyvvu_engine import PolicyEngine
from kyvvu_engine.schemas import ActionKind, Behavior
from rich.console import Console

from kyvvu import try_cmd


def _private_engine_imports(tree: ast.AST) -> list[str]:
    forbidden: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if module.split(".")[0] != "kyvvu_engine":
                continue
            if module == "kyvvu_engine.engine" or any(
                segment.startswith("_") for segment in module.split(".")[1:]
            ):
                forbidden.append(module)
            for alias in node.names:
                if alias.name.startswith("_") or (alias.asname or "").startswith("_"):
                    forbidden.append(f"{module}.{alias.name}")
                if module == "kyvvu_engine" and alias.name == "engine":
                    forbidden.append(f"{module}.engine")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                segments = alias.name.split(".")
                if segments[0] != "kyvvu_engine":
                    continue
                if alias.name == "kyvvu_engine.engine" or any(
                    segment.startswith("_") for segment in segments[1:]
                ) or (alias.asname or "").startswith("_"):
                    forbidden.append(alias.name)

    return forbidden


def test_trial_command_imports_only_public_engine_path_apis() -> None:
    source = Path(try_cmd.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert _private_engine_imports(tree) == []


@pytest.mark.parametrize("statement", [
    "from kyvvu_engine.rules import _helpers",
    "from kyvvu_engine import _resolve_field",
    "from kyvvu_engine._internal import PublicName",
    "from kyvvu_engine.rules._helpers import _get_prop",
    "import kyvvu_engine._internal",
    "from kyvvu_engine.engine import PolicyEngine",
])
def test_private_engine_imports_are_detected_even_when_reexported(statement: str) -> None:
    assert _private_engine_imports(ast.parse(statement))


def test_trial_command_has_no_private_policy_path_enumerator() -> None:
    source = Path(try_cmd.__file__).read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert not any(
        isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "_policy_paths"
        for node in ast.walk(tree)
    )


def test_trial_warning_uses_engine_unresolved_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    behavior = Behavior(
        agent_id="agent-1", task_id="task-1",
        timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc),
        kind=ActionKind.step_exec, step_name="run_command",
    )
    policy = {
        "name": "Require input", "rule_type": "field_not_empty",
        "params": {"field": "input.command"},
        "enforcement_point": "step_execution",
    }
    calls: list[list[Behavior]] = []

    def unresolved_paths(self: PolicyEngine, behaviors: list[Behavior]) -> list[SimpleNamespace]:
        calls.append(behaviors)
        return [SimpleNamespace(
            policy_name="Require input", param="field", path="input.command",
        )]

    monkeypatch.setattr(PolicyEngine, "unresolved_paths", unresolved_paths, raising=False)
    output = StringIO()
    monkeypatch.setattr(try_cmd, "err_console", Console(file=output, width=120))

    try_cmd._warn_unresolved_paths([policy], [behavior])

    assert calls == [[behavior]]
    assert "Require input" in output.getvalue()
    assert "input.command" in output.getvalue()


@pytest.mark.parametrize('quiet', [False, True])
@pytest.mark.parametrize('record_failure', [False, True])
def test_trial_plugin_honors_quiet_context_and_retains_errors(monkeypatch, tmp_path, quiet, record_failure):
    import json
    from typer.testing import CliRunner
    from kyvvu.cli_plugin import app as plugin

    host = typer.Typer()

    @host.callback()
    def root(ctx: typer.Context):
        ctx.meta['kyvvu.quiet'] = quiet
        ctx.meta['kyvvu.verbosity'] = 0

    host.add_typer(plugin, name='try')
    manifest = tmp_path / 'mock.yaml'
    manifest.write_text('name: test\npolicies:\n- name: test\n  rule_type: field_not_empty\n'
                        '  params: {field: input.command}\n  severity: low\n  enforcement_point: step_execution\n')
    monkeypatch.setattr(PolicyEngine, 'unresolved_paths', lambda self, behaviors: [
        SimpleNamespace(policy_name='test', path='typo.path')])
    monkeypatch.setattr(try_cmd.trial_marker, 'record_run', lambda **kwargs: None)
    flags = ['--record-trial'] if record_failure else []
    result = CliRunner().invoke(host, ['try', '--manifest', str(manifest), '--json', *flags])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)['policies_enforcing'] == 1
    assert ('typo.path' in result.stderr) is not quiet
    assert ('Could not write' in result.stderr) is (record_failure and not quiet)
    if quiet:
        assert result.stderr == ''
    failure = CliRunner().invoke(host, ['try', '--manifest', str(tmp_path / 'missing.yaml'), '--json'])
    assert failure.exit_code == 1
    assert 'Error:' in failure.stderr
