# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""The docs mapping table is generated from the template and stays in sync.

``scripts/generate-mapping-table.py --check`` fails when the per-rule table in
``docs/integrations/acs.md`` no longer matches ``acs.template.yaml``. This test
runs that check, so a template change that is not reflected in the docs fails.
It also asserts every template rule appears in the generated block.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

import yaml

_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "generate-mapping-table.py"
_TEMPLATE = Path(__file__).resolve().parents[1] / "kyvvu_acs" / "templates" / "acs.template.yaml"


def _load_generator() -> object:
    spec = importlib.util.spec_from_file_location("generate_mapping_table", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docs_mapping_table_is_up_to_date() -> None:
    """The generated table in the docs matches the current template."""
    generator = _load_generator()
    assert generator.main(["--check"]) == 0, "run scripts/generate-mapping-table.py"


def test_every_rule_appears_in_the_table() -> None:
    """Every rule id in the template is a row in the generated table."""
    generator = _load_generator()
    table = generator.build_table()
    rules = yaml.safe_load(_TEMPLATE.read_text(encoding="utf-8")).get("rules", [])
    for rule in rules:
        assert f"`{rule['id']}`" in table, f"rule {rule['id']} missing from the generated table"
