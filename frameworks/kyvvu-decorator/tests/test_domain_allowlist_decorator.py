"""End to end: a ``domain_allowlist`` policy driven through ``@kv.step`` (#577).

The rule is scoped to ``step.resource`` and treats a missing host as a
violation, so a destination passed in a parameter the template does not read
cannot slip through. A local ``step.resource`` with no destination is blocked
too, which is the documented consequence; declaring the host in code fixes it.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu import Kyvvu, KyvvuBlockedError
from kyvvu._task_context import _current_task_id
from kyvvu_engine import KyvvuSettings

_MANIFEST = """\
name: t
version: "1"
policies:
  - name: allow-domains
    description: d
    rule_type: domain_allowlist
    params:
      allowed_domains: ["example.com"]
      target_kinds: ["step.resource"]
    severity: critical
    enforcement_point: step_execution
"""


@pytest.fixture
def kv(tmp_path: Path):
    _current_task_id.set(None)
    manifest = tmp_path / "m.yaml"
    manifest.write_text(_MANIFEST, encoding="utf-8")
    client = Kyvvu(
        agent_id="a1",
        settings=KyvvuSettings(
            policy_file=str(manifest),
            log_location=None,
            incident_location=None,
            sweep_enabled=False,
        ),
    )
    yield client
    _current_task_id.set(None)
    if client._runner is not None:
        client._runner.stop()


def _call(kv: Kyvvu, fn, *args, **kwargs):
    """Run *fn* in its own task; a block ends the task, so each call needs one."""
    task_id = kv.start_task()
    result = fn(*args, **kwargs)
    kv.end_task(task_id)
    return result


def test_allowed_url_passes_and_others_are_blocked(kv: Kyvvu) -> None:
    @kv.step(kind="step.resource", verb="GET")
    def fetch(url: str) -> str:
        return "ok"

    assert _call(kv, fetch, url="api.example.com") == "ok"
    assert _call(kv, fetch, url="https://api.example.com/x") == "ok"
    with pytest.raises(KyvvuBlockedError):
        _call(kv, fetch, url="evil.io")
    with pytest.raises(KyvvuBlockedError):
        _call(kv, fetch, url="https://evil.io/api.example.com")


def test_local_resource_without_destination_is_blocked(kv: Kyvvu) -> None:
    @kv.step(kind="step.resource", verb="GET")
    def read_faq(q: str) -> str:
        return "ok"

    with pytest.raises(KyvvuBlockedError):
        _call(kv, read_faq, "hours")


def test_destination_in_a_parameter_not_called_url_is_blocked(kv: Kyvvu) -> None:
    """The bypass the required scope closes: endpoint= used to yield an empty host."""
    @kv.step(kind="step.resource", verb="GET")
    def fetch(endpoint: str) -> str:
        return "ok"

    with pytest.raises(KyvvuBlockedError):
        _call(kv, fetch, endpoint="evil.io")


def test_declaring_the_host_in_code_satisfies_the_rule(kv: Kyvvu) -> None:
    @kv.step(
        kind="step.resource",
        verb="GET",
        properties={"target": {"host": "api.example.com"}},
    )
    def read_faq(q: str) -> str:
        return "ok"

    assert _call(kv, read_faq, "hours") == "ok"
