"""What the shipped example does with real ACS hooks."""
from importlib.resources import files
from pathlib import Path

import pytest

from tests._support import GuardianHooks

EXAMPLE = Path(str(files("kyvvu_acs"))) / "manifests" / "example.yaml"


@pytest.mark.parametrize(("tool", "arguments", "policy"), [
    ("read_file", {"path": "/work/a.py"}, None),
    ("write_file", {"path": "/work/a.py"}, None),
    ("bash", {"command": "make"}, "Running code needs an approval"),
])
def test_the_example(tmp_path, tool, arguments, policy):
    hooks = GuardianHooks(EXAMPLE, tmp_path / "logs")
    with hooks.client:
        hooks.post("steps/sessionStart", {})
        decision = hooks.post("steps/toolCallRequest", {
            "tool": {"name": tool}, "arguments": {key: {"value": value} for key, value in arguments.items()},
        })
    assert (decision["decision"] == "allow") == (policy is None), decision
    if policy:
        assert policy in str(decision)
