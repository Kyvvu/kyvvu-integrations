"""The offline trial reports its context and copyable next commands."""

import json
from io import StringIO

import pytest
from rich.console import Console

from kyvvu import try_cmd


@pytest.mark.parametrize("environment", [None, "staging", "production"])
def test_trial_environment(monkeypatch, capsys, tmp_path, environment):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("KV_ENVIRONMENT", raising=False)
    if environment is not None:
        monkeypatch.setenv("KV_ENVIRONMENT", environment)
    output = StringIO()
    monkeypatch.setattr(try_cmd, "console", Console(file=output, width=80))

    try_cmd.try_command()
    assert f"Environment     {environment or 'development'}" in output.getvalue()
    try_cmd.try_command(as_json=True)
    assert json.loads(capsys.readouterr().out)["environment"] == (environment or "development")


@pytest.mark.parametrize("width", [40, 80])
def test_next_commands_are_unbroken(monkeypatch, width):
    output = StringIO()
    monkeypatch.setattr(try_cmd, "console", Console(file=output, width=width))

    try_cmd._render_next_steps("example")

    lines = output.getvalue().splitlines()
    for command, explanation in [
        ("kyvvu try --manifest path/to/manifest.yaml", "enforce a manifest of your own"),
        ("kyvvu try --steps path/to/steps.yaml", "run your own behavior path"),
        ("kyvvu-serve --policy-file <manifest.yaml>", "same policies over HTTP"),
        ("kyvvu init", "scaffold an agent that runs with no account"),
    ]:
        assert any(command in line and explanation in line for line in lines), output.getvalue()
