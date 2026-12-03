"""Tests for FrameworkAdapter base class.

Uses a test subclass with template_name = "decorator" (built-in).
No framework-specific imports — verifies the base class in isolation.
"""
from __future__ import annotations

from unittest.mock import MagicMock

import pytest
from kyvvu_engine import KyvvuSettings
from kyvvu_templates import BehaviorTemplate

from kyvvu import FrameworkAdapter, Kyvvu
from kyvvu._task_context import _current_task_id
from kyvvu.exceptions import KyvvuConfigError
from kyvvu.schemas import TASK_BOUNDARY_KINDS, Action, ActionKind, Behavior, EvalContext, EvalResult
from tests.template_helpers import covering_yaml


@pytest.fixture(autouse=True)
def clear_task_context():
    _current_task_id.set(None)
    yield
    _current_task_id.set(None)


class StubAdapter(FrameworkAdapter):
    """Test subclass using the built-in decorator template."""
    template_name = "decorator"


def _make_adapter(**kwargs: object) -> StubAdapter:
    kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
    mock_runner = MagicMock()
    mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
    kv._runner = mock_runner
    return StubAdapter(kv, **kwargs)  # type: ignore[arg-type]


def _own(adapter: StubAdapter, *task_ids: str) -> None:
    """Make *task_ids* tasks the adapter opened and that are still active."""
    adapter.owned_tasks.update(task_ids)
    adapter.kv._active_tasks.update(task_ids)


# ---------------------------------------------------------------------------
# _match
# ---------------------------------------------------------------------------


class TestMatch:

    def test_match_delegates_to_template(self):
        adapter = _make_adapter()
        result = adapter.match({"kind": "step.model", "name": "chat"})
        assert result is not None
        assert result["kind"] == "step.model"

    def test_match_returns_none_for_unknown(self):
        adapter = _make_adapter()
        result = adapter.match({"kind": "step.nonexistent"})
        assert result is None


# ---------------------------------------------------------------------------
# Task lifecycle
# ---------------------------------------------------------------------------


class TestEmitTaskStart:

    def test_opens_task_and_calls_runner(self):
        adapter = _make_adapter()
        ctx = {"name": "run_agent"}
        tid = adapter.emit_task_start(ctx)
        assert tid is not None
        assert _current_task_id.get() == tid
        adapter.kv.runner.evaluate.assert_called_once()
        adapter.kv.runner.record.assert_called_once()
        intended: Behavior = adapter.kv.runner.evaluate.call_args[0][0]
        assert intended.kind == ActionKind.task_start


class TestEmitTaskEnd:

    def test_closes_task_and_flushes(self):
        adapter = _make_adapter()
        adapter.emit_task_start({"name": "start"})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        adapter.emit_task_end({"name": "end"})
        adapter.kv.runner.end_task.assert_called_once()
        assert _current_task_id.get() is None


class TestEmitTaskError:

    def test_emits_error_and_flushes(self):
        adapter = _make_adapter()
        adapter.emit_task_start({"name": "start"})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        adapter.emit_task_error({"name": "err"}, RuntimeError("boom"))
        adapter.kv.runner.end_task.assert_called_once()
        assert _current_task_id.get() is None


# ---------------------------------------------------------------------------
# Two-phase step emission
# ---------------------------------------------------------------------------


class TestEmitAndRecordStep:

    def test_emit_then_record_produces_evaluate_and_record(self):
        adapter = _make_adapter()
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data={"prompt": "hello"}, step_run_id="run-1")
        adapter.kv.runner.evaluate.assert_called_once()

        adapter.record_step("run-1", output={"status": "success", "result": "world"})
        adapter.kv.runner.record.assert_called_once()
        recorded: Behavior = adapter.kv.runner.record.call_args[0][0]
        assert recorded.output["status"] == "success"

    def test_completed_step_uses_default_output_in_record_and_export(self):
        kv = Kyvvu(
            agent_id="ag-default-output",
            settings=KyvvuSettings(policies=[], log_location="none", sweep_enabled=False),
        )
        sink = MagicMock()
        sink.runs_inline = True
        sink.export_task.return_value = True
        kv.runner._exporters.append(sink)
        adapter = StubAdapter(kv)
        task_id = adapter.emit_task_start({})
        adapter.emit_step(
            {"kind": "step.model", "name": "llm", "task_id": task_id},
            input_data=None,
            step_run_id="run-default-output",
        )
        assert "run-default-output" in adapter.pending_steps

        adapter.record_step("run-default-output", output=None)

        recorded = [
            step for step in kv.runner._engine.get_history(task_id)
            if step.kind == ActionKind.step_model
        ]
        assert len(recorded) == 1
        assert recorded[0].output is not None
        assert recorded[0].output["status"] == "success"
        assert "execution_time_seconds" in recorded[0].output

        adapter.emit_task_end({}, task_id=task_id)
        sink.export_task.assert_called_once()
        exported = [
            step for step in sink.export_task.call_args.args[2]
            if step["kind"] == "step.model"
        ]
        assert len(exported) == 1
        assert exported[0]["output"] == recorded[0].output
        assert all(value is not None for value in exported[0].values())

    def test_emit_without_record_leaves_pending(self):
        adapter = _make_adapter()
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-orphan")
        assert "run-orphan" in adapter.pending_steps

    def test_record_unknown_run_id_is_noop(self):
        adapter = _make_adapter()
        # Should not raise
        adapter.record_step("nonexistent")
        adapter.kv.runner.record.assert_not_called()

    def test_unmatched_context_is_recorded_as_step_unknown(self):
        """unknown-step recording: a step the template has no rule for is recorded, not dropped."""
        adapter = _make_adapter()
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.nonexistent", "task_id": _current_task_id.get(), "name": "odd"}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-miss")
        evaluated = adapter.kv.runner.evaluate.call_args.args[0]
        assert (evaluated.kind, evaluated.step_name) == (ActionKind.step_unknown, "odd")
        assert "run-miss" in adapter.pending_steps


# ---------------------------------------------------------------------------
# _resolve_root
# ---------------------------------------------------------------------------


class TestResolveRoot:

    def test_root_returns_itself(self):
        adapter = _make_adapter()
        root = adapter.resolve_root("run-A", parent_run_id=None, opening_root=True)
        assert root == "run-A"

    def test_nested_returns_root(self):
        adapter = _make_adapter()
        adapter.resolve_root("run-A", parent_run_id=None, opening_root=True)
        _own(adapter, "run-A")
        root = adapter.resolve_root("run-B", parent_run_id="run-A")
        assert root == "run-A"

    def test_deeply_nested_resolves(self):
        adapter = _make_adapter()
        adapter.resolve_root("run-A", parent_run_id=None, opening_root=True)
        _own(adapter, "run-A")
        adapter.resolve_root("run-B", parent_run_id="run-A")
        root = adapter.resolve_root("run-C", parent_run_id="run-B")
        assert root == "run-A"

    def test_unknown_parent_is_refused(self, caplog):
        adapter = _make_adapter()
        with pytest.raises(KyvvuConfigError, match="Cannot resolve callback"):
            adapter.resolve_root("run-X", parent_run_id="run-unknown")
        assert "unknown or closed parent" in caplog.text
        assert adapter.root_run_ids == {}


# ---------------------------------------------------------------------------
# _end_task_once
# ---------------------------------------------------------------------------


class TestEndTaskOnce:

    def test_called_twice_emits_once(self):
        calls = []

        def emit() -> None:
            calls.append(1)

        adapter = _make_adapter()
        _own(adapter, "t1")
        adapter.end_task_once("t1", emit)
        adapter.end_task_once("t1", emit)
        assert calls == [1]

    def test_different_task_ids_both_emit(self):
        calls: list[str] = []

        adapter = _make_adapter()
        _own(adapter, "t1", "t2")
        adapter.end_task_once("t1", lambda: calls.append("t1"))
        adapter.end_task_once("t2", lambda: calls.append("t2"))
        assert calls == ["t1", "t2"]


# ---------------------------------------------------------------------------
# Template resolution
# ---------------------------------------------------------------------------


class TestTemplateResolution:

    def test_kwarg_wins(self, tmp_path):
        yaml_file = tmp_path / "custom.yaml"
        yaml_file.write_text(covering_yaml("custom"))
        custom = BehaviorTemplate.from_path(yaml_file)
        kv = Kyvvu(api_key="k", agent_id="a")
        adapter = StubAdapter(kv, template=custom)
        assert adapter.template.name == "custom"

    def test_env_var_overrides_builtin(self, tmp_path, monkeypatch):
        yaml_file = tmp_path / "env.yaml"
        yaml_file.write_text(covering_yaml("from-env"))
        monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(yaml_file))
        kv = Kyvvu(api_key="k", agent_id="a")
        adapter = StubAdapter(kv)
        assert adapter.template.name == "from-env"

    def test_builtin_used_by_default(self, monkeypatch):
        monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)
        kv = Kyvvu(api_key="k", agent_id="a")
        adapter = StubAdapter(kv)
        assert adapter.template.name == "decorator"


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


class TestDeclaredToolsInEvalContext:
    """Verify that _emit_step passes declared_tools to EvalContext."""

    def test_emit_step_includes_declared_tools_in_eval_context(self):
        adapter = _make_adapter()
        adapter.kv._declared_tools = ["search_web", "summarize_text"]
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-tools")

        eval_ctx: EvalContext = adapter.kv.runner.evaluate.call_args[0][1]
        assert eval_ctx.agent_allowed_tools == ["search_web", "summarize_text"]

    def test_emit_step_declared_tools_none_when_not_set(self):
        adapter = _make_adapter()
        # _declared_tools is None by default
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-no-tools")

        eval_ctx: EvalContext = adapter.kv.runner.evaluate.call_args[0][1]
        assert eval_ctx.agent_allowed_tools is None


# ---------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------


class TestBuildPropertiesHook:
    """the adapter contract P2.1: subclasses inject properties via _build_properties only."""

    def test_build_properties_hook_is_used(self):
        """A subclass overriding _build_properties enriches the emitted step."""

        class PropAdapter(FrameworkAdapter):
            template_name = "decorator"

            def build_properties(self, matched, context, step_run_id):
                props = super().build_properties(matched, context, step_run_id)
                props["injected"] = {"by": "hook"}
                return props

        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner
        adapter = PropAdapter(kv)

        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-1")
        emitted: Behavior = adapter.kv.runner.evaluate.call_args[0][0]
        assert emitted.properties.get("injected") == {"by": "hook"}

    def test_base_build_properties_passes_template_props_through(self):
        adapter = _make_adapter()
        matched = {"properties": {"a": 1}}
        out = adapter.build_properties(matched, {}, "run-x")
        assert out == {"a": 1}
        # Returns a fresh dict (no aliasing into the template).
        assert out is not matched["properties"]


class TestOnBlockHook:
    """the adapter contract P2.1/P2.4: _on_block is invoked when a step is blocked."""

    def test_on_block_called_on_block(self):
        from kyvvu.exceptions import KyvvuBlockedError

        calls = []

        class BlockAdapter(FrameworkAdapter):
            template_name = "decorator"

            def on_block(self, task_id, exc):
                calls.append((task_id, exc))

        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
        mock_runner = MagicMock()
        kv._runner = mock_runner
        adapter = BlockAdapter(kv)

        adapter.emit_task_start({})
        tid = _current_task_id.get()
        block = KyvvuBlockedError(
            EvalResult(action=Action.block, risk_score=1.0), step_name="step.model"
        )
        mock_runner.evaluate.side_effect = block

        ctx = {"kind": "step.model", "name": "llm", "task_id": tid}
        with pytest.raises(KyvvuBlockedError):
            adapter.emit_step(ctx, input_data=None, step_run_id="run-block")
        assert len(calls) == 1
        assert calls[0][0] == tid


class TestSafeEndTask:
    """the adapter contract P2.3: a benign flush failure must not crash the host framework."""

    def test_flush_failure_does_not_propagate(self):
        adapter = _make_adapter()
        adapter.ended_tasks.clear()
        _own(adapter, "t-1")

        def boom() -> None:
            raise RuntimeError("transient exporter failure")

        # Must not raise.
        adapter.safe_end_task("t-1", boom)
        # Guard still records the task as ended (no retry storm).
        assert "t-1" in adapter.ended_tasks

    def test_block_during_flush_propagates(self):
        from kyvvu.exceptions import KyvvuBlockedError

        adapter = _make_adapter()
        adapter.ended_tasks.clear()
        _own(adapter, "t-2")

        def blocked() -> None:
            raise KyvvuBlockedError(
                EvalResult(action=Action.block, risk_score=1.0), step_name="task.end"
            )

        with pytest.raises(KyvvuBlockedError):
            adapter.safe_end_task("t-2", blocked)


class TestStepTypeParity:
    """the adapter contract P2.6: the decorator and the callback adapter agree on kind.

    ``kind`` is what policies match on, so the two code paths that can
    emit the same logical step must label it identically. Otherwise
    enforcement would depend on which path an agent happens to use.
    """

    def test_callback_adapter_emits_the_requested_step_type(self):
        adapter = _make_adapter()
        adapter.emit_task_start({})
        adapter.kv.runner.reset_mock()
        adapter.kv.runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)

        ctx = {"kind": "step.model", "name": "llm", "task_id": _current_task_id.get()}
        adapter.emit_step(ctx, input_data=None, step_run_id="run-step")
        emitted: Behavior = adapter.kv.runner.evaluate.call_args[0][0]
        assert emitted.kind == ActionKind.step_model
        assert not hasattr(emitted, "granularity")

    def test_decorator_and_callback_agree_on_step_type(self):
        kv = Kyvvu(api_url="http://test", api_key="KvKey-test", agent_key="a", agent_id="ag-1")
        mock_runner = MagicMock()
        mock_runner.evaluate.return_value = EvalResult(action=Action.allow, risk_score=0.0)
        kv._runner = mock_runner

        kv.start_task("t-parity")

        @kv.step(ActionKind.step_model)
        def chat():
            return "ok"

        chat()
        dec_behavior: Behavior = next(
            c.args[0] for c in mock_runner.evaluate.call_args_list
            if c.args[0].kind == ActionKind.step_model
        )
        assert dec_behavior.kind == ActionKind.step_model

    def test_task_start_is_emitted_as_a_task_boundary_step(self):
        """The boundary atom is a step, and is identifiable as a boundary."""
        adapter = _make_adapter()
        adapter.emit_task_start({})
        emitted: Behavior = adapter.kv.runner.evaluate.call_args[0][0]
        assert emitted.kind is ActionKind.task_start
        assert emitted.kind in TASK_BOUNDARY_KINDS


class TestImport:

    def test_importable_from_kyvvu(self):
        from kyvvu import FrameworkAdapter as FA
        assert FA is FrameworkAdapter
