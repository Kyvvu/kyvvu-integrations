"""decorator integration callers use the renamed action vocabulary from either public import path."""

from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize("module_name", ["kyvvu", "kyvvu.schemas"])
def test_sdk_exports_the_engine_action_kind_and_task_boundaries(module_name: str) -> None:
    engine_schemas = importlib.import_module("kyvvu_engine.schemas")
    module = importlib.import_module(module_name)
    assert module.ActionKind is engine_schemas.ActionKind
    assert module.TASK_BOUNDARY_KINDS is engine_schemas.TASK_BOUNDARY_KINDS


@pytest.mark.parametrize("module_name", ["kyvvu", "kyvvu.schemas"])
@pytest.mark.parametrize("old_name", ["StepType", "TASK_BOUNDARY_STEP_TYPES"])
def test_sdk_has_no_old_vocabulary_exports(module_name: str, old_name: str) -> None:
    module = importlib.import_module(module_name)
    assert not hasattr(module, old_name)
