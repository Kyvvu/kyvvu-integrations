# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Guards for the four task-boundary markers.

Three properties, each of which was silently violated before:

1. The decorator template covers **all four** boundary types. It used to omit
   ``task.idle`` entirely, so every idle marker fell through to a synthesized
   fallback dict.
2. An uncovered boundary type **raises**. The fallback silently cost the caller
   the template's property extraction and changed the resolved ``step_name``.
3. A boundary marker carries **no** ``input`` and **no** ``output`` — that is
   what lets a consumer read an absent ``output`` on a behavioral step as an
   *intended* action rather than waiting for a result that never comes
   (AAG ``docs/model.md`` §2.2).
"""

from unittest.mock import MagicMock

import pytest
from kyvvu_engine.schemas import TASK_BOUNDARY_KINDS, ActionKind

from kyvvu.core import Kyvvu
from kyvvu.exceptions import KyvvuConfigError
from kyvvu.templates import load as load_template


@pytest.fixture
def kv() -> Kyvvu:
    """A Kyvvu instance with a mocked runner, so nothing leaves the process."""
    instance = Kyvvu(
        api_url="http://localhost:8000",
        api_key="KvKey-test",
        agent_id="ag-1",
    )
    instance._runner = MagicMock()
    return instance


class TestTemplateCoversEveryBoundaryType:
    """The decorator template must match all four, not three."""

    @pytest.mark.parametrize(
        "kind", sorted(TASK_BOUNDARY_KINDS, key=lambda s: s.value)
    )
    def test_decorator_template_matches(self, kind: ActionKind) -> None:
        template = load_template("decorator")
        matched = template.match({"kind": kind.value})
        assert matched, f"decorator template has no rule for {kind.value!r}"
        assert matched["kind"] == kind.value

    def test_all_four_boundary_types_are_covered(self) -> None:
        """Belt and braces: the set itself has four members."""
        assert len(TASK_BOUNDARY_KINDS) == 4


class TestUncoveredBoundaryTypeRaises:
    """A template gap is a bug, not a degraded mode."""

    def test_build_task_behavior_raises_when_unmatched(self, kv: Kyvvu) -> None:
        kv._template = MagicMock()
        kv._template.name = "stub"
        kv._template.match.return_value = None

        with pytest.raises(KyvvuConfigError, match="no rule matching"):
            kv._build_task_behavior(ActionKind.task_start, "ag-1", "t1")

    def test_the_error_names_the_offending_step_type(self, kv: Kyvvu) -> None:
        kv._template = MagicMock()
        kv._template.name = "stub"
        kv._template.match.return_value = None

        with pytest.raises(KyvvuConfigError, match=r"task\.idle"):
            kv._build_task_behavior(ActionKind.task_idle, "ag-1", "t1")


class TestMarkersCarryNoOutput:
    """Every recorded boundary marker leaves ``output`` unset."""

    def _recorded(self, kv: Kyvvu):
        return [c.args[0] for c in kv.runner.record.call_args_list]

    def test_start_and_end_markers_have_no_output(self, kv: Kyvvu) -> None:
        tid = kv.start_task("t1")
        kv.end_task(tid)

        markers = self._recorded(kv)
        assert len(markers) == 2
        for m in markers:
            assert m.kind in TASK_BOUNDARY_KINDS
            assert m.output is None, f"{m.kind.value} carries an output"
            assert m.input is None, f"{m.kind.value} carries an input"

    def test_kind_conveys_status_without_redundant_task_fields(self, kv: Kyvvu) -> None:
        tid = kv.start_task("t1")
        kv.end_task(tid)

        start, end = self._recorded(kv)
        assert start.kind == ActionKind.task_start
        assert end.kind == ActionKind.task_end
        assert not {"status", "name", "description"} & start.properties.get("task", {}).keys()
        assert not {"status", "name", "description"} & end.properties.get("task", {}).keys()

    def test_error_marker_records_the_exception_in_properties(
        self, kv: Kyvvu
    ) -> None:
        tid = kv.start_task("t1")
        kv.error_task(tid, error=RuntimeError("boom"))

        error_marker = self._recorded(kv)[-1]
        assert error_marker.kind == ActionKind.task_error
        assert error_marker.output is None
        assert "status" not in error_marker.properties.get("task", {})
        assert "boom" in error_marker.properties["error"]


class TestIdleLeavesTheTaskOpen:
    """``task.idle`` is a pause, not a close.

    AAG §2.1: memory is assumed to persist across the idle period and there is
    no explicit resume marker — the next action on the task signals resumption.
    """

    def test_idle_records_a_marker(self, kv: Kyvvu) -> None:
        tid = kv.start_task("t1")
        kv.idle_task(tid)

        idle = [c.args[0] for c in kv.runner.record.call_args_list][-1]
        assert idle.kind == ActionKind.task_idle
        assert idle.output is None
        assert "status" not in idle.properties.get("task", {})

    def test_idle_does_not_end_the_task(self, kv: Kyvvu) -> None:
        tid = kv.start_task("t1")
        kv.idle_task(tid)

        kv.runner.end_task.assert_not_called()
        assert tid in kv._active_tasks

    def test_the_task_stays_active_for_later_steps(self, kv: Kyvvu) -> None:
        tid = kv.start_task("t1")
        kv.idle_task(tid)

        # Resumption is implicit: end_task must still resolve the active task
        # without the caller re-supplying it.
        kv.end_task()
        assert tid not in kv._active_tasks

    def test_idle_without_an_active_task_raises(self, kv: Kyvvu) -> None:
        with pytest.raises(KyvvuConfigError, match="no active task to idle"):
            kv.idle_task()
