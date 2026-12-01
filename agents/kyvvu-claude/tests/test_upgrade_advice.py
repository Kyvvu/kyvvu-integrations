"""Upgrade the environment that actually owns the hook."""

import sys

import pytest

from kyvvu_claude import policy_state


@pytest.mark.parametrize("prefix,commands,absent", [
    ("/home/user/.local/share/uv/tools/kyvvu-claude", ["uv tool upgrade kyvvu-claude"], ["pip install"]),
    ("/home/user/.local/share/uv/tools/kyvvu-cli",
     ["uv tool install kyvvu-claude", "kyvvu-claude setup --repair"], ["uv tool upgrade kyvvu-claude"]),
    ("/project/.venv", ["uv tool upgrade kyvvu-claude", "pip install -U kyvvu-claude"], []),
])
def test_local_upgrade_advice(prefix, commands, absent, monkeypatch):
    monkeypatch.setattr(sys, "prefix", prefix)
    remedy = policy_state.upgrade_remedy()
    for command in commands:
        assert command in remedy
    for command in absent:
        assert command not in remedy
