# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The README's snippets for approvals and personal data run as published."""

from __future__ import annotations

import builtins
import os
import re
from pathlib import Path
from typing import Any, Dict

import pytest

import kyvvu

_README = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")


def _snippet(heading: str) -> str:
    """The first ``python`` block under *heading*."""
    match = re.search(r"```python\n(.*?)```", _README.split(f"\n### {heading}\n")[1], re.S)
    assert match
    return match.group(1)


@pytest.fixture(autouse=True)
def offline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    for name in [name for name in os.environ if name.startswith("KV_")]:
        monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)  # No project .env can supply a credential.
    monkeypatch.setenv("KV_LOG_LOCATION", "none")
    monkeypatch.setenv("KV_INCIDENT_LOCATION", "none")


@pytest.mark.parametrize("answer", ["yes", "no"])
def test_the_approval_snippet_deletes_only_after_a_yes(
    answer: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(builtins, "input", lambda *args: answer)
    source = compile(_snippet("Give an approval"), "README.md#approval", "exec")
    namespace: Dict[str, Any] = {"__name__": "__readme__"}
    try:
        if answer == "yes":
            exec(source, namespace)  # noqa: S102 - our own docs
        else:
            with pytest.raises(kyvvu.GateDenied):
                exec(source, namespace)  # noqa: S102
        assert ("Deleted c-1" in capsys.readouterr().out) == (answer == "yes")
    finally:
        namespace["kv"].runner.stop()


def test_the_personal_data_snippet_blocks_a_later_send() -> None:
    source = _snippet("Label a tool that reads personal data")
    assert source.rstrip().endswith("kv.end_task()")
    namespace: Dict[str, Any] = {"__name__": "__readme__"}
    exec(source.rstrip().removesuffix("kv.end_task()"), namespace)  # noqa: S102 - our own docs
    kv = namespace["kv"]
    try:
        @kv.step(kind="step.resource", verb="POST")
        def send_mail() -> None:
            raise AssertionError("the body of a blocked step ran")

        with pytest.raises(kyvvu.KyvvuBlockedError, match="personal data") as blocked:
            send_mail()
        kv.error_task(error=blocked.value)
    finally:
        kv.runner.stop()
