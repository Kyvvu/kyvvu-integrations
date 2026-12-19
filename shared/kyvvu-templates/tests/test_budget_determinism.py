"""Mapping results do not depend on host scheduling or elapsed time."""
import time
from itertools import count
from pathlib import Path

import pytest
import yaml

from kyvvu_templates import BehaviorTemplate, limits


@pytest.mark.parametrize('integration,module,template_name', [
    ('acs', 'kyvvu_acs', 'acs'), ('claude', 'kyvvu_claude', 'claude-code'),
])
def test_captured_template_suite_with_slow_clock(monkeypatch, integration, module, template_name):
    root = Path(__file__).resolve().parents[3] / 'harnesses' / f'kyvvu-{integration}'
    template = BehaviorTemplate.from_path(root / module / 'templates' / f'{template_name}.template.yaml')
    cases = yaml.safe_load((root / 'events/captured.yaml').read_text())['cases']
    expected = [case['expected'] for case in cases]
    assert [template.match(case['context']) for case in cases] == expected
    assert any(result is not None for result in expected)
    # Each clock read simulates a second spent descheduled on a busy host.
    clock = count()
    monkeypatch.setattr(time, 'monotonic', lambda: float(next(clock)))
    monkeypatch.setattr(limits, 'monotonic', time.monotonic, raising=False)
    assert [template.match(case['context']) for case in cases] == expected
