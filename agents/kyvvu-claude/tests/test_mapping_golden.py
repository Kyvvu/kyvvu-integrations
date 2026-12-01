"""Frozen outputs captured from the pre-refactor mapper and its existing suite.

Only generated action IDs and processing timestamps are excluded. Inputs,
outputs, properties, boundary metadata and trusted-name markers are compared.
"""
import json
from pathlib import Path

import pytest

from kyvvu_claude import mapper
from kyvvu_engine import ActionKind

CASES = json.loads((Path(__file__).parent / "fixtures" / "mapping-golden.json").read_text())


@pytest.mark.parametrize("case", CASES, ids=lambda c: c["function"])
def test_mapping_matches_original_output(case):
    arguments = dict(case["arguments"])
    if "kind" in arguments:
        arguments["kind"] = ActionKind(arguments["kind"])
    behavior = getattr(mapper, case["function"])(**arguments)
    assert behavior.model_dump(mode="json", exclude={"timestamp", "action_id"}) == case["expected"]

    assert behavior._trusted_step_name == case["trusted_step_name"]
