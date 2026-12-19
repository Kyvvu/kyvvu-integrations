"""``cross_execution_rate_limit`` is refused at load in the decorator integration.

The retired rule is absent from the registry, so a policy naming it raises on
first use of the runner.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu import Kyvvu, PolicyLoadError
from kyvvu_engine import KyvvuSettings

_MANIFEST = """\
name: t
version: "1"
policies:
  - name: rate
    description: d
    rule_type: cross_execution_rate_limit
    params:
      kind: "step.model"
      max_count: 1
      window_minutes: 60
    severity: critical
    enforcement_point: step_execution
"""


def test_policy_file_with_the_rule_raises_at_load(tmp_path: Path) -> None:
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
    with pytest.raises(PolicyLoadError) as excinfo:
        client.runner
    assert "unknown rule_type 'cross_execution_rate_limit'" in str(excinfo.value)
