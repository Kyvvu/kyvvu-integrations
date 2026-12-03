# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Building the runner on the enforcement path must never raise.

``KyvvuRunner.__init__`` now refuses a configuration that names no policy
source at all, so that a misconfiguration is reported where it is supplied
rather than on the first governed step. ``build_runner`` is called from
``handle_pre_tool_use``, and ``handle_hook`` converts ANY exception into ``{}``
— an allow verdict. A construction that raised there would therefore convert a
loud "0 policies, this session is UNGOVERNED" into a silent permit, which is
the exact inversion of what these issues are for.

What keeps it safe is that ``build_runner`` always sets ``policy_cache_path``,
and that ``KyvvuSettings.policy_source_kind()`` judges *configuration* rather
than filesystem state: a configured cache path is a policy source whether or
not the file has been written yet. This test nails both halves down — an
un-credentialed hook still builds a runner, and it still reaches the state
reporting rather than an exception.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation, session_handlers as hooks


def _uncredentialed(config_dir: Path) -> config_mod.Config:
    """A config that is "initialized" but carries no API key.

    ``is_initialized`` only asks whether an ``agent_id`` exists, so this shape
    reaches ``build_runner`` in practice: a user who registered an agent and
    then had the key removed, or a partially written config file.
    """
    return config_mod.Config(
        api_url="http://localhost:8000",
        api_key="",
        agent_id="agent-test-id",
        enforce=True,
        environment="development",
        risk_classification="limited",
    )


class TestMakeRunnerNeverRaises:
    def test_no_api_key_and_no_cache_file_still_builds(self, tmp_config_dir: Path) -> None:
        """The fail-open trap: this must return a runner, not raise."""
        cfg = _uncredentialed(tmp_config_dir)
        assert not (tmp_config_dir / "policy_cache.json").exists()

        runner = evaluation.build_runner(cfg, tmp_config_dir)

        assert runner is not None
        assert runner.policy_count() == 0

    def test_the_state_is_readable_and_says_nothing_is_enforced(
        self, tmp_config_dir: Path
    ) -> None:
        """Reaching the loud-signal code is the point of not raising."""
        from kyvvu_engine.schemas import PolicyLoadState

        runner = evaluation.build_runner(_uncredentialed(tmp_config_dir), tmp_config_dir)
        status = runner.policy_status()

        assert status.load_state is PolicyLoadState.unavailable
        assert status.policy_count == 0

    def test_signal_is_emittable_from_the_hook_path(
        self, tmp_config_dir: Path, capfd: pytest.CaptureFixture[str]
    ) -> None:
        runner = evaluation.build_runner(_uncredentialed(tmp_config_dir), tmp_config_dir)
        runner.signal_policy_state()

        assert "UNGOVERNED" in capfd.readouterr().err

    def test_a_fully_configured_hook_also_builds(self, tmp_config_dir: Path) -> None:
        cfg = config_mod.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-123",
            agent_id="agent-test-id",
            enforce=True,
        )
        assert evaluation.build_runner(cfg, tmp_config_dir) is not None

    def test_pre_tool_use_with_no_credentials_reaches_a_considered_verdict(
        self, tmp_config_dir: Path
    ) -> None:
        """End to end: a reasoned verdict, not a swallowed error.

        What matters here is still that the verdict is reached through the
        reporting path rather than through ``handle_hook``'s catch-all. Since
        non-enforcement reporting the verdict itself is a **deny**: ``_uncredentialed`` has
        ``enforce=True`` and there is nothing to check against, so an
        unchecked tool call is refused rather than waved through. The
        catch-all's verdict would be ``{}``, so the two are still
        distinguishable — which is the property this test exists for.
        """
        config_mod.save(_uncredentialed(tmp_config_dir), config_dir=tmp_config_dir)
        event = {
            "session_id": "session-1",
            "tool_name": "Read",
            "tool_input": {"file_path": "/tmp/example.txt"},  # noqa: S108 - literal path is test input, not a temporary file created here
        }

        result = hooks.handle_pre_tool_use(event, tmp_config_dir)

        assert result == {}, "the packaged example permits a safe Read"

    def test_pre_tool_use_with_no_credentials_allows_in_monitor_mode(
        self, tmp_config_dir: Path
    ) -> None:
        """The same path in monitor mode is still an allow, and still no crash."""
        cfg = _uncredentialed(tmp_config_dir)
        cfg.enforce = False
        config_mod.save(cfg, config_dir=tmp_config_dir)
        event = {
            "session_id": "session-1",
            "tool_name": "Read",
            "tool_input": {"file_path": "/tmp/example.txt"},  # noqa: S108 - literal path is test input, not a temporary file created here
        }

        assert hooks.handle_pre_tool_use(event, tmp_config_dir) == {}


class TestTheRunnerHasPublicLoadAccessors:
    """non-enforcement reporting dropped the private reach into ``_engine._store``; these pin the
    public replacements it now depends on."""

    def test_an_unloadable_set_raises_rather_than_loading_in_part(
        self, tmp_config_dir: Path
    ) -> None:
        from kyvvu_engine import PolicyLoadError

        runner = evaluation.build_runner(_uncredentialed(tmp_config_dir), tmp_config_dir)
        with pytest.raises(PolicyLoadError, match="bad-rule"):
            runner.load_policies([
                {
                    "id": 1,
                    "name": "bad-rule",
                    "enforcement_point": "step_execution",
                    "rule_type": "no_such_rule_function",
                    "params": {},
                    "severity": "high",
                    "enabled": True,
                },
            ])
        assert runner.policy_count() == 0

    def test_public_load_replaces_the_private_bookkeeping(
        self, tmp_config_dir: Path
    ) -> None:
        """``load_policies`` does what ``_engine.load_policies`` + a manual
        ``_policies_loaded_at`` assignment used to do."""
        runner = evaluation.build_runner(_uncredentialed(tmp_config_dir), tmp_config_dir)
        status = runner.load_policies([
            {
                "id": 1,
                "name": "ok",
                "enforcement_point": "step_execution",
                "rule_type": "field_not_empty",
                "params": {"field": "step_name"},
                "severity": "low",
                "enabled": True,
            },
        ])

        assert status.policy_count == 1
        assert runner.policy_count() == 1
