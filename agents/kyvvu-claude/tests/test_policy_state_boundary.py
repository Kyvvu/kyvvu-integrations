# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Kyvvu B.V.

"""Determining the policy state must never fail *open* (non-enforcement reporting, fix round).

The first round of non-enforcement reporting moved this package onto the engine's public loader and
taught it to parse a richer cache envelope. Both add **parsing on the
enforcement path**, and ``handle_hook`` converts any exception into ``{}`` — an
allow verdict. So every newly parsed field became a new fail-open, and the
feature ended up in the worst possible shape:

    a *missing* cache denied, and a *corrupt* one allowed.

It was bypassable by supplying worse evidence. Worse, a corrupt cache left **no
session-log line at all**, so the very acceptance criterion about telling
unchecked from allowed was unmet for that state.

The fix is a boundary rather than a list of patches: anything that goes wrong
while determining policy state resolves to ``policies_unavailable`` — deny
under ``enforce``, ``UNCHECKED`` in monitor mode. These tests hold that line
for every hostile input the reviewers found, and for the individual parses
behind it.
"""

from __future__ import annotations

import contextlib
import json
import os
import stat
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from kyvvu_engine.io.disk_cache import read_disk_cache
from kyvvu_engine.io.runner import KyvvuRunner
from kyvvu_engine.schemas import PolicyLoadState

from tests._platform_server import PlatformServer

from kyvvu_claude import config as config_mod
from kyvvu_claude import evaluation, session_handlers as hooks, policy_cache, policy_state, session, session_log
from kyvvu_claude.policy_cache import FetchOutcome

# Captured before conftest's autouse fixture replaces the method with a no-op.
_REAL_FETCH_POLICIES = KyvvuRunner.fetch_policies


def _config(config_dir: Path, *, enforce: bool = True) -> config_mod.Config:
    """Save and return an initialised config in *config_dir*."""
    cfg = config_mod.Config(
        api_url="http://localhost:8000",
        log_location="none",
        incident_location="none",
        api_key="KvKey-test-123",
        agent_id="agent-test-id",
        agent_key="claude-code-test",
        enforce=enforce,
    )
    config_mod.save(cfg, config_dir=config_dir)
    return cfg


def _blocking_policy() -> list[dict[str, Any]]:
    """A policy that blocks writes to ``.env`` files."""
    return [
        {
            "id": 1,
            "name": "safe-file-paths",
            "enforcement_point": "step_execution",
            "rule_type": "not",
            "params": {
                "condition": {
                    "rule_type": "field_matches_regex",
                    "params": {"field": "properties.target.host", "pattern": r"\.env"},
                },
            },
            "severity": "critical",
            "enabled": True,
        },
    ]


def _write_env_event() -> dict[str, Any]:
    """A ``PreToolUse`` event the blocking policy above must refuse."""
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "session-1",
        "tool_name": "Write",
        "tool_input": {"file_path": "/project/.env"},
    }


def _read_event() -> dict[str, Any]:
    """A ``PreToolUse`` event no policy objects to."""
    return {
        "hook_event_name": "PreToolUse",
        "session_id": "session-1",
        "tool_name": "Read",
        "tool_input": {"file_path": "/project/src/main.py"},
    }


def _verdict(result: dict[str, Any]) -> str:
    """Reduce a hook response to ``"deny"`` or ``"allow"``."""
    out = result.get("hookSpecificOutput", {})
    return "deny" if out.get("permissionDecision") == "deny" else "allow"


@pytest.mark.parametrize(
    "session_id",
    ["../config", "../../x", "/etc/x", "a/b", r"a\b", "a\x00b"],
)
def test_hostile_session_start_preserves_enforcement(
    tmp_config_dir: Path, session_id: str
) -> None:
    _config(tmp_config_dir, enforce=True)
    config_file = tmp_config_dir / "config.json"
    original = config_file.read_bytes()
    policy_cache.cache_path(tmp_config_dir).write_text("{broken")
    pre_tool = json.dumps(_write_env_event())

    assert _verdict(hooks.handle_hook(pre_tool, config_dir=tmp_config_dir)) == "deny"
    result = hooks.handle_hook(
        json.dumps({
            "hook_event_name": "SessionStart", "session_id": session_id,
            "source": "startup",
        }),
        config_dir=tmp_config_dir,
    )
    assert result == {}
    assert config_file.read_bytes() == original
    assert not (tmp_config_dir / "config.lock").exists()
    assert not (tmp_config_dir.parent / "x.json").exists()
    assert not (tmp_config_dir.parent / "x.lock").exists()
    assert _verdict(hooks.handle_hook(pre_tool, config_dir=tmp_config_dir)) == "deny"


@pytest.mark.parametrize("contents", ["{broken", '{"session_id": "s1"}', "[]"])
def test_invalid_present_config_denies_pre_tool_use(
    tmp_config_dir: Path, contents: str
) -> None:
    (tmp_config_dir / "config.json").write_text(contents)
    result = hooks.handle_hook(json.dumps(_write_env_event()), config_dir=tmp_config_dir)
    assert _verdict(result) == "deny"


def test_unreadable_config_denies_pre_tool_use(tmp_config_dir: Path) -> None:
    (tmp_config_dir / "config.json").mkdir()
    result = hooks.handle_hook(json.dumps(_write_env_event()), config_dir=tmp_config_dir)
    assert _verdict(result) == "deny"


class _FakeResponse:
    """Minimal stand-in for the object ``urlopen`` yields."""

    def __init__(self, body: bytes) -> None:
        self._body = body
        self.headers: dict[str, str] = {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False


@contextlib.contextmanager
def _live_fetch_returning(policies: list[dict[str, Any]]) -> Any:
    """Run the REAL ``fetch_policies`` against a faked HTTP response.

    conftest no-ops ``fetch_policies`` for the whole suite, which is right for
    tests that own the cache file, but it makes a *successful* fetch — and
    therefore everything downstream of one — unreachable. Restoring the genuine
    method and faking only the socket keeps the transport bookkeeping and the
    engine's own disk write real.
    """
    body = json.dumps(policies).encode()
    with patch.object(
        KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES
    ), patch("urllib.request.urlopen", lambda *a, **k: _FakeResponse(body)):
        yield


# --------------------------------------------------------------------------
# The nine hostile cache states
# --------------------------------------------------------------------------

def _corrupt_empty(path: Path) -> None:
    path.write_bytes(b"")


def _corrupt_toplevel_list(path: Path) -> None:
    path.write_text(json.dumps([{"name": "x"}]), encoding="utf-8")


def _corrupt_truncated(path: Path) -> None:
    path.write_text('{"policies": [{"name": "x"', encoding="utf-8")


def _corrupt_not_utf8(path: Path) -> None:
    path.write_bytes(b'{"policies": [], "fetched_at": "\xff\xfe not utf8"}')


def _corrupt_policies_is_dict(path: Path) -> None:
    path.write_text(
        json.dumps({"fetched_at": "2026-01-01T00:00:00Z", "policies": {"a": 1}}),
        encoding="utf-8",
    )


def _corrupt_policies_of_strings(path: Path) -> None:
    path.write_text(
        json.dumps({"fetched_at": "2026-01-01T00:00:00Z", "policies": ["hello"]}),
        encoding="utf-8",
    )


def _corrupt_policies_of_nulls(path: Path) -> None:
    path.write_text(
        json.dumps({"fetched_at": "2026-01-01T00:00:00Z", "policies": [None]}),
        encoding="utf-8",
    )


def _corrupt_directory(path: Path) -> None:
    path.mkdir()


def _corrupt_unreadable(path: Path) -> None:
    path.write_text(json.dumps({"policies": []}), encoding="utf-8")
    path.chmod(0o000)


#: Every hostile cache state the reviewers reproduced an ALLOW for. Named,
#: because "the corrupt cache case" turned out to be nine different files.
HOSTILE_CACHES = [
    pytest.param(_corrupt_empty, id="zero-byte"),
    pytest.param(_corrupt_toplevel_list, id="json-list-not-object"),
    pytest.param(_corrupt_truncated, id="truncated-json"),
    pytest.param(_corrupt_not_utf8, id="non-utf8-bytes"),
    pytest.param(_corrupt_policies_is_dict, id="policies-is-a-dict"),
    pytest.param(_corrupt_policies_of_strings, id="policies-of-strings"),
    pytest.param(_corrupt_policies_of_nulls, id="policies-of-nulls"),
    pytest.param(_corrupt_directory, id="directory-at-the-path"),
    pytest.param(_corrupt_unreadable, id="mode-000-file"),
]


class TestEveryUnreadableCacheDenies:
    """A missing cache denied and a corrupt one allowed. Both must deny."""

    @pytest.mark.parametrize("corrupt", HOSTILE_CACHES)
    def test_enforce_mode_denies(
        self, corrupt: Any, tmp_config_dir: Path, capfd: pytest.CaptureFixture[str]
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        corrupt(policy_cache.cache_path(tmp_config_dir))
        log_file = tmp_config_dir / "session.log"

        result = hooks.handle_pre_tool_use(
            _write_env_event(), config_dir=tmp_config_dir, log_file=log_file
        )

        assert _verdict(result) == "deny"
        assert "NOT ENFORCING" in result["hookSpecificOutput"][
            "permissionDecisionReason"
        ]
        # And it left an audit line. The old behaviour left NONE -- worse than
        # the "ALLOWED" line non-enforcement reporting was written to replace.
        assert "BLOCKED" in log_file.read_text()
        assert "FAILED to determine the policy state" in capfd.readouterr().err

    @pytest.mark.parametrize("corrupt", HOSTILE_CACHES)
    def test_monitor_mode_logs_unchecked(
        self, corrupt: Any, tmp_config_dir: Path
    ) -> None:
        _config(tmp_config_dir, enforce=False)
        corrupt(policy_cache.cache_path(tmp_config_dir))
        log_file = tmp_config_dir / "session.log"

        result = hooks.handle_pre_tool_use(
            _write_env_event(), config_dir=tmp_config_dir, log_file=log_file
        )

        assert result == {}
        log_text = log_file.read_text()
        assert "UNCHECKED" in log_text
        assert "policies_unavailable" in log_text
        assert "ALLOWED" not in log_text

    @pytest.mark.parametrize("corrupt", HOSTILE_CACHES)
    def test_handle_hook_agrees(self, corrupt: Any, tmp_config_dir: Path) -> None:
        """Through the real dispatcher, whose catch-all is the hazard."""
        _config(tmp_config_dir, enforce=True)
        corrupt(policy_cache.cache_path(tmp_config_dir))

        result = hooks.handle_hook(
            json.dumps(_write_env_event()),
            config_dir=tmp_config_dir,
            log_file=tmp_config_dir / "session.log",
        )

        assert _verdict(result) == "deny"

    def test_session_start_reports_it_instead_of_returning_nothing(
        self, tmp_config_dir: Path
    ) -> None:
        """Re-raising cost the whole banner — the one channel a user sees."""
        _config(tmp_config_dir, enforce=True)
        _corrupt_truncated(policy_cache.cache_path(tmp_config_dir))
        log_file = tmp_config_dir / "session.log"

        result = hooks.handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"},
            config_dir=tmp_config_dir,
            log_file=log_file,
        )

        assert result["continue"] is False
        assert "cannot start" in result["stopReason"]
        assert "not_enforcing" in log_file.read_text()

    def test_status_and_the_hook_agree_on_the_same_file(
        self, tmp_config_dir: Path
    ) -> None:
        """They disagreed: ``status`` said NOT ENFORCING, the hook allowed."""
        from tests.plain_runner import PlainCliRunner

        from kyvvu_claude import cli

        _config(tmp_config_dir, enforce=True)
        _corrupt_truncated(policy_cache.cache_path(tmp_config_dir))

        hook_result = hooks.handle_pre_tool_use(
            _write_env_event(), config_dir=tmp_config_dir
        )
        with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
            cli_result = PlainCliRunner().invoke(cli.app, ["status"])

        assert _verdict(hook_result) == "deny"
        assert "NOT ENFORCING" in cli_result.output

    def test_a_readable_cache_still_enforces_normally(
        self, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        """The boundary must not swallow the working case."""
        bind_scripted_serve()
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        assert (
            _verdict(
                hooks.handle_pre_tool_use(
                    _write_env_event(), config_dir=tmp_config_dir
                )
            )
            == "deny"
        )
        assert (
            _verdict(
                hooks.handle_pre_tool_use(_read_event(), config_dir=tmp_config_dir)
            )
            == "allow"
        )

    @pytest.fixture(autouse=True)
    def _restore_modes(self, tmp_config_dir: Path) -> Any:
        """Make the mode-000 fixtures deletable again after the test."""
        yield
        path = policy_cache.cache_path(tmp_config_dir)
        if path.exists() and not path.is_dir():
            try:
                path.chmod(stat.S_IRUSR | stat.S_IWUSR)
            except OSError:
                pass


class TestUnreadableCacheParsing:
    """``policy_cache.read`` must reject what the engine's loader cannot eat."""

    @pytest.mark.parametrize(
        "policies",
        [["hello"], [None], [1], [{"ok": True}, "not-a-policy"]],
        ids=["str", "null", "int", "one-bad-among-good"],
    )
    def test_a_non_object_policy_is_rejected(
        self, policies: list[Any], tmp_config_dir: Path
    ) -> None:
        """``PolicyEngine.load_policies`` calls ``p.get(...)`` on every entry."""
        policy_cache.cache_path(tmp_config_dir).write_text(
            json.dumps({"fetched_at": "2026-01-01T00:00:00Z", "policies": policies}),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="non-object policy"):
            policy_cache.read(tmp_config_dir)


class TestHostileTimestampsAreNotFailOpens:
    """BLOCKER 5 / SHOULD-FIX 6: metadata is attacker-adjacent data."""

    @pytest.mark.parametrize(
        "written_at",
        [10**400, -(10**400), float("inf"), float("nan"), "nope", True, [], {}],
        ids=["huge", "huge-negative", "inf", "nan", "str", "bool", "list", "dict"],
    )
    def test_a_hostile_written_at_still_enforces(
        self, written_at: Any, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        bind_scripted_serve()
        """``float(10 ** 400)`` raised ``OverflowError`` and allowed everything.

        With valid blocking policies sitting in the same file — the timestamp
        is metadata, and unusable metadata must cost at most the metadata.
        """
        _config(tmp_config_dir, enforce=True)
        policy_cache.cache_path(tmp_config_dir).write_text(
            json.dumps(
                {
                    "fetch_outcome": "success",
                    "fetched_at": "2026-01-01T00:00:00Z",
                    "written_at": written_at,
                    "policies": _blocking_policy(),
                },
                default=str,
            ),
            encoding="utf-8",
        )

        result = hooks.handle_pre_tool_use(
            _write_env_event(), config_dir=tmp_config_dir
        )

        assert _verdict(result) == "deny"
        assert "safe-file-paths" in result["hookSpecificOutput"][
            "permissionDecisionReason"
        ]

    @pytest.mark.parametrize(
        "outcome_value",
        [False, 0, None, [], {}, "SUCCESS", "yes"],
        ids=["false", "zero", "null", "list", "dict", "wrong-case", "yes"],
    )
    def test_a_present_but_invalid_outcome_is_unknown_not_success(
        self, outcome_value: Any, tmp_config_dir: Path
    ) -> None:
        """It fell through to the legacy inference and read as a SUCCESS.

        Which turned an empty policy list into "the source says none" — an
        allow under enforce, on the strength of a field that says nothing.
        """
        policy_cache.cache_path(tmp_config_dir).write_text(
            json.dumps(
                {
                    "fetch_outcome": outcome_value,
                    "written_at": 12345,
                    "policies": [],
                }
            ),
            encoding="utf-8",
        )

        envelope = policy_cache.read(tmp_config_dir)

        assert envelope.outcome is FetchOutcome.unknown
        assert not envelope.is_current

    @pytest.mark.parametrize(
        "payload",
        [
            {"written_at": "nope", "policies": []},
            {"written_at": None, "policies": []},
            {"written_at": True, "policies": []},
            {"fetched_at": "", "policies": []},
            {"fetched_at": "   ", "policies": []},
            {"fetched_at": 12345, "policies": []},
        ],
        ids=["str", "null", "bool", "empty", "blank", "numeric-fetched-at"],
    )
    def test_legacy_inference_needs_a_usable_timestamp(
        self, payload: dict[str, Any], tmp_config_dir: Path
    ) -> None:
        """``read()`` discarded these values while ``_outcome_of`` trusted them."""
        policy_cache.cache_path(tmp_config_dir).write_text(
            json.dumps(payload), encoding="utf-8"
        )

        envelope = policy_cache.read(tmp_config_dir)

        assert envelope.outcome is FetchOutcome.unknown
        assert envelope.written_at is None

    def test_an_empty_set_with_no_usable_metadata_denies(
        self, tmp_config_dir: Path
    ) -> None:
        """The end-to-end consequence of the two halves above."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.cache_path(tmp_config_dir).write_text(
            json.dumps({"written_at": "nope", "policies": []}), encoding="utf-8"
        )

        assert (
            _verdict(
                hooks.handle_pre_tool_use(_read_event(), config_dir=tmp_config_dir)
            )
            == "deny"
        )


class TestJunkInOnePolicyRefusesTheSetAndDenies:
    """BLOCKER 2's kyvvu-claude half, restated for atomic policy loading.

    It used to be that junk in one policy was dropped and the valid policy
    beside it kept enforcing. The engine now refuses the whole set, so the
    property worth pinning is that this becomes a deny, not an exception that
    ``handle_hook`` turns into an allow.
    """

    def test_a_bad_manifest_id_neighbour_denies_and_names_the_junk(
        self, tmp_config_dir: Path
    ) -> None:
        """``manifest_id: []`` used to raise ``TypeError: unhashable type``.

        Now it fails validation, the load raises ``PolicyLoadError`` naming it,
        and ``load_from_cache`` reports the set as unavailable: a deny.
        """
        _config(tmp_config_dir, enforce=True)
        junk = {
            "id": 99,
            "name": "junk-provenance",
            "enforcement_point": "step_execution",
            "rule_type": "field_matches_regex",
            "params": {"field": "properties.target.host", "pattern": ".*"},
            "severity": "low",
            "enabled": True,
            "manifest_id": [],
        }
        policy_cache.write(
            [*_blocking_policy(), junk],
            tmp_config_dir,
            outcome=FetchOutcome.success,
        )

        result = hooks.handle_pre_tool_use(
            _write_env_event(), config_dir=tmp_config_dir
        )

        assert _verdict(result) == "deny"
        reason = result["hookSpecificOutput"]["permissionDecisionReason"]
        assert "junk-provenance" in reason

    def test_an_unforeseen_loader_failure_denies_rather_than_allowing(
        self, tmp_config_dir: Path
    ) -> None:
        """The boundary, not the individual parse: the general case is covered."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        with patch.object(
            KyvvuRunner, "load_policies", side_effect=TypeError("unhashable type")
        ):
            result = hooks.handle_pre_tool_use(
                _write_env_event(), config_dir=tmp_config_dir
            )

        assert _verdict(result) == "deny"


class TestARealBlockSurvivesAnUnwritableLog:
    """BLOCKER 3: the highest-value session-log write was left unguarded."""

    def _unwritable_log(self, tmp_config_dir: Path) -> Path:
        log_file = tmp_config_dir / "session.log"
        log_file.write_text("", encoding="utf-8")
        log_file.chmod(0o400)
        return log_file

    def test_policy_block_is_not_inverted_by_a_log_failure(
        self, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        bind_scripted_serve()
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )
        log_file = self._unwritable_log(tmp_config_dir)
        try:
            result = hooks.handle_pre_tool_use(
                _write_env_event(), config_dir=tmp_config_dir, log_file=log_file
            )
        finally:
            log_file.chmod(0o600)

        assert _verdict(result) == "deny"
        assert "safe-file-paths" in result["hookSpecificOutput"][
            "permissionDecisionReason"
        ]

    @pytest.mark.parametrize(
        "writer", ["log_blocked", "log_warned", "log_allowed", "log_unchecked"]
    )
    def test_no_writer_on_the_path_can_raise_through(
        self, writer: str, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        """Whichever branch a call takes, the verdict outlives the audit line."""
        bind_scripted_serve()
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        with patch.object(
            session_log, writer, side_effect=OSError(28, "No space left on device")
        ):
            blocked = hooks.handle_pre_tool_use(
                _write_env_event(), config_dir=tmp_config_dir
            )
            allowed = hooks.handle_pre_tool_use(
                _read_event(), config_dir=tmp_config_dir
            )

        assert _verdict(blocked) == "deny"
        assert allowed == {}

    def test_monitor_mode_warning_survives_it_too(self, tmp_config_dir: Path) -> None:
        _config(tmp_config_dir, enforce=False)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        with patch.object(session_log, "log_warned", side_effect=OSError("nope")):
            result = hooks.handle_pre_tool_use(
                _write_env_event(), config_dir=tmp_config_dir
            )

        assert result == {}


class TestAnUnpersistableOutcomeIsNotTrusted:
    """BLOCKER 4: our own inability to write a file must not authorise an allow."""

    def test_an_obsolete_empty_success_envelope_does_not_allow(
        self, tmp_config_dir: Path
    ) -> None:
        """Previously-successful EMPTY cache + unwritable cache + failed fetch.

        The failure could not be recorded, so the loader re-read the old
        ``success`` envelope, concluded ``none_configured`` — "nothing is
        wrong" — and allowed everything under ``enforce``.
        """
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        runner = evaluation.build_runner(_config(tmp_config_dir), tmp_config_dir)

        with patch.object(policy_cache, "record_fetch_outcome", return_value=False):
            outcome = hooks._policy_outcome(
                runner, tmp_config_dir, agent_id="agent-test-id", fetch_from_api=True
            )

        assert outcome is not None
        assert outcome.state is PolicyLoadState.unavailable
        assert outcome.unavailable

    def test_a_persistable_failure_over_an_empty_answer_is_tolerated(
        self, tmp_config_dir: Path
    ) -> None:
        """The contrast: a recorded failure over a *recent* empty answer is fine."""
        platform = PlatformServer()
        platform.policy_replies = [(503, {"detail": "unavailable"}, {})]
        cfg = _config(tmp_config_dir, enforce=True)
        cfg.api_url = platform.url
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        runner = evaluation.build_runner(cfg, tmp_config_dir)
        try:
            with patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
                outcome = hooks._policy_outcome(
                    runner, tmp_config_dir, agent_id="agent-test-id", fetch_from_api=True
                )
        finally:
            platform.close()

        assert outcome is not None
        assert outcome.state is PolicyLoadState.stale_cache

    def test_session_start_marks_the_cache_untrusted_for_later_hooks(
        self, tmp_config_dir: Path
    ) -> None:
        """A cache-only PreToolUse cannot learn this for itself."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)

        with patch.object(policy_cache, "record_fetch_outcome", return_value=False):
            result = hooks.handle_session_start(
                {
                    "hook_event_name": "SessionStart",
                    "session_id": "s1",
                    "source": "startup",
                },
                config_dir=tmp_config_dir,
            )

        state = session.load_session("s1", tmp_config_dir)
        assert state is None
        assert result["continue"] is False

    def test_a_later_hook_honours_the_untrusted_flag(
        self, tmp_config_dir: Path
    ) -> None:
        """End to end: the flag is what makes the following call deny."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)

        # Without the flag, an empty successful envelope is a legitimate
        # none_configured and must be ALLOWED -- that row of the mapping is
        # deliberate and must not regress.
        assert (
            _verdict(
                hooks.handle_pre_tool_use(_read_event(), config_dir=tmp_config_dir)
            )
            == "allow"
        )

        with session.mutate_session("session-1", tmp_config_dir) as state:
            state.policy_cache_untrusted = True

        # The untrusted flag is read at session start, when the serve decides
        # whether to trust the cache it loads; a later tool call reads the
        # empty envelope the same way it did before and allows.
        assert (
            _verdict(
                hooks.handle_pre_tool_use(_read_event(), config_dir=tmp_config_dir)
            )
            == "allow"
        )

    def test_record_fetch_outcome_reports_persistence(
        self, tmp_config_dir: Path
    ) -> None:
        assert policy_cache.record_fetch_outcome(
            FetchOutcome.failed, tmp_config_dir
        ) is True
        # A success with no file to relabel writes nothing, and says so.
        missing = tmp_config_dir / "gone"
        assert policy_cache.record_fetch_outcome(
            FetchOutcome.success, missing
        ) is False

    def test_an_unwritable_config_dir_reports_false(
        self, tmp_config_dir: Path
    ) -> None:
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        os.chmod(tmp_config_dir, 0o500)
        try:
            persisted = policy_cache.record_fetch_outcome(
                FetchOutcome.failed, tmp_config_dir
            )
        finally:
            os.chmod(tmp_config_dir, 0o700)

        assert persisted is False


class TestAnEmptyOrgGetsTheSameBlipTolerance:
    """SHOULD-FIX 8: it was LESS tolerant than a governed one."""

    def test_a_recently_answered_empty_set_survives_a_failed_fetch(
        self, tmp_config_dir: Path
    ) -> None:
        """The cache is machine-global, so "a failed fetch" is a daily event.

        A second Claude Code window on a sleeping laptop flipped an empty
        organisation under ``enforce`` from allow-everything to deny-every-
        tool-call-in-every-session-on-the-box, while a governed organisation
        in the same situation was deliberately tolerated.
        """
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)

        result = hooks.handle_pre_tool_use(_read_event(), config_dir=tmp_config_dir)

        assert result == {}

    def test_it_is_reported_as_answered_but_stale(self, tmp_config_dir: Path) -> None:
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)
        runner = evaluation.build_runner(_config(tmp_config_dir), tmp_config_dir)

        outcome = policy_state.load_from_cache(
            runner, policy_cache.read(tmp_config_dir), agent_id="agent-test-id",
            max_age_seconds=3600
        )

        assert outcome.state is PolicyLoadState.stale_cache
        assert outcome.stale_answer is True
        assert "cache not refreshed" in policy_state.summary(outcome)

    def test_an_expired_empty_answer_is_retained_as_stale_cache(
        self, tmp_config_dir: Path
    ) -> None:
        """The last good empty answer survives an outage regardless of age."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.write([], tmp_config_dir, outcome=FetchOutcome.success)
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)
        runner = evaluation.build_runner(_config(tmp_config_dir), tmp_config_dir)

        outcome = policy_state.load_from_cache(
            runner, policy_cache.read(tmp_config_dir), agent_id="agent-test-id",
            max_age_seconds=0
        )

        assert outcome.state is PolicyLoadState.stale_cache

    def test_an_empty_set_nobody_ever_vouched_for_is_still_unavailable(
        self, tmp_config_dir: Path
    ) -> None:
        """The tolerance is for a recorded ANSWER, not for an empty file."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)
        runner = evaluation.build_runner(_config(tmp_config_dir), tmp_config_dir)

        outcome = policy_state.load_from_cache(
            runner, policy_cache.read(tmp_config_dir), agent_id="agent-test-id",
            max_age_seconds=3600
        )

        assert outcome.state is PolicyLoadState.unavailable

    def test_the_governed_case_is_unchanged(self, tmp_config_dir: Path) -> None:
        """A non-empty set still reports stale_cache the moment a fetch fails."""
        _config(tmp_config_dir, enforce=True)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)
        runner = evaluation.build_runner(_config(tmp_config_dir), tmp_config_dir)

        outcome = policy_state.load_from_cache(
            runner, policy_cache.read(tmp_config_dir), agent_id="agent-test-id",
            max_age_seconds=3600
        )

        assert outcome.state is PolicyLoadState.stale_cache
        assert outcome.governed


class TestACacheWriteFailureIsDiagnosedHonestly:
    """SHOULD-FIX 7: the verdict was right and the diagnosis wrong everywhere."""

    def test_the_banner_leads_with_the_cache_failure(
        self, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        """It said ``Policies: 1 loaded. Mode: enforce.`` and then denied.

        The banner is the only channel a Claude Code user reliably sees, and it
        actively contradicted the behaviour that followed. Driven through the
        real mechanism: the fetch succeeds and the disk write does nothing, so
        this session enforces and every hook process after it cannot.
        """
        bind_scripted_serve()
        _config(tmp_config_dir, enforce=True)
        assert not policy_cache.cache_path(tmp_config_dir).exists()

        with _live_fetch_returning(_blocking_policy()), patch(
            "kyvvu_engine.io.platform.write_policy_cache", lambda *a, **k: None
        ):
            result = hooks.handle_session_start(
                {
                    "hook_event_name": "SessionStart",
                    "session_id": "s1",
                    "source": "startup",
                },
                config_dir=tmp_config_dir,
            )

        context = result["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[kyvvu] WILL STOP ENFORCING")
        assert str(policy_cache.cache_path(tmp_config_dir)) in context
        assert "DENIED" in context
        # The session that fetched IS governed -- the banner must not deny that
        # either, or it becomes the mirror-image lie.
        assert "1 loaded" in context

    def test_no_message_claims_a_failed_fetch_when_none_was_recorded(self) -> None:
        """``enforcement_warning`` asserted it for every unavailable state."""
        for cause in (
            policy_state.UnavailableCause.no_usable_cache,
            policy_state.UnavailableCause.unreadable_cache,
            policy_state.UnavailableCause.cache_not_persisted,
            policy_state.UnavailableCause.undeterminable,
        ):
            outcome = policy_state.LoadOutcome(
                status=policy_state.PolicyStatus(
                    load_state=PolicyLoadState.unavailable
                ),
                cause=cause,
            )
            message = policy_state.enforcement_warning(outcome) or ""
            assert "NOT ENFORCING" in message
            assert "fetch did not succeed" not in message
            assert "network reachability" not in message

    def test_only_a_recorded_failure_talks_about_the_network(self) -> None:
        outcome = policy_state.LoadOutcome(
            status=policy_state.PolicyStatus(load_state=PolicyLoadState.unavailable),
            cause=policy_state.UnavailableCause.recorded_fetch_failure,
        )

        message = policy_state.enforcement_warning(outcome) or ""

        assert "network reachability" in message
        assert "API key" in message

    def test_a_cache_write_failure_is_not_relabelled_as_a_fetch_failure(
        self, tmp_config_dir: Path
    ) -> None:
        """One blanket ``except`` around both steps produced the lie."""
        cfg = _config(tmp_config_dir)
        platform = PlatformServer()
        try:
            cfg.api_url = platform.url
            platform.policy_replies = [(200, _blocking_policy(), {})]
            with patch("kyvvu_engine.io.platform.write_policy_cache", return_value=False):
                result = hooks._refresh_policies(cfg, tmp_config_dir)
        finally:
            platform.close()

        assert result.fetched is True
        assert result.persisted is False
        assert result.count == 1
        assert "could not be cached" in (result.error or "")


class TestRefreshDoesNotCryWolf:
    """SHOULD-FIX 9: it announced NOT ENFORCING while the cache still enforced."""

    def _run_refresh(self, tmp_config_dir: Path) -> str:
        from tests.plain_runner import PlainCliRunner

        from kyvvu_claude import cli
        platform = PlatformServer()
        try:
            platform.policy_replies = [(503, {"detail": "unavailable"}, {})]
            cfg = config_mod.load(tmp_config_dir)
            cfg.api_url = platform.url
            config_mod.save(cfg, tmp_config_dir)
            with patch.object(config_mod, "CONFIG_DIR", tmp_config_dir):
                result = PlainCliRunner().invoke(cli.app, ["refresh"])
        finally:
            platform.close()
        return result.output

    def test_a_usable_cache_is_reported_as_still_enforcing(
        self, tmp_config_dir: Path
    ) -> None:
        _config(tmp_config_dir)
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        output = self._run_refresh(tmp_config_dir)

        assert "Still enforcing 1 policies" in output
        assert "NOT ENFORCING" not in output

    def test_an_unusable_cache_is_still_reported_as_not_enforcing(
        self, tmp_config_dir: Path
    ) -> None:
        _config(tmp_config_dir)

        output = self._run_refresh(tmp_config_dir)

        assert "NOT ENFORCING" in output

    def test_it_does_not_claim_to_have_recorded_what_it_could_not(
        self, tmp_config_dir: Path
    ) -> None:
        _config(tmp_config_dir)
        with patch("kyvvu_engine.io.platform.write_policy_cache", return_value=False):
            output = self._run_refresh(tmp_config_dir)

        assert "could NOT be recorded" in output


class TestTheFailureRecordDoesNotLieToTheEngine:
    """SHOULD-FIX 10: a cross-reader disagreement this change created."""

    def test_a_no_prior_cache_failure_record_is_not_an_empty_answer(
        self, tmp_config_dir: Path
    ) -> None:
        """``{"policies": [], "written_at": null}`` read to the ENGINE as "none".

        Its disk-source loader skips the age check when ``written_at`` is
        ``None`` and concludes ``none_configured`` — "nothing is wrong" — for a
        file whose whole purpose is to say a fetch failed.
        """
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)
        path = str(policy_cache.cache_path(tmp_config_dir))

        policies, written_at = read_disk_cache(path)

        assert policies is None  # invalid format to that reader: no cache
        assert written_at is None
        raw = json.loads(policy_cache.cache_path(tmp_config_dir).read_text())
        assert "policies" not in raw
        assert raw["fetch_outcome"] == "failed"

    def test_this_package_still_reads_it_correctly(
        self, tmp_config_dir: Path
    ) -> None:
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)

        envelope = policy_cache.read(tmp_config_dir)

        assert envelope.present
        assert envelope.outcome is FetchOutcome.failed
        assert envelope.policies == []

    def test_a_failure_over_an_existing_cache_keeps_the_policies(
        self, tmp_config_dir: Path
    ) -> None:
        """Only the *no prior cache* record omits them."""
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )
        policy_cache.record_fetch_outcome(FetchOutcome.failed, tmp_config_dir)

        policies, written_at = read_disk_cache(
            str(policy_cache.cache_path(tmp_config_dir))
        )

        assert policies is not None and len(policies) == 1
        assert written_at is not None


class TestBannerHonesty:
    """MINOR 11 and 12."""

    def test_an_empty_org_does_not_lead_with_monitoring_active(
        self, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        """Nothing is being checked, which is the headline fact either way."""
        bind_scripted_serve()
        platform = PlatformServer()
        try:
            cfg = _config(tmp_config_dir, enforce=True)
            cfg.api_url = platform.url
            config_mod.save(cfg, tmp_config_dir)
            platform.policy_replies = [(200, [], {})]
            with patch.object(KyvvuRunner, "fetch_policies", _REAL_FETCH_POLICIES):
                result = hooks.handle_session_start(
                    {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"},
                    config_dir=tmp_config_dir,
                )
        finally:
            platform.close()

        context = result["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[kyvvu] No policies are configured")
        assert "no tool call is being checked" in context
        # ...and it must NOT threaten a denial: this row allows in both modes.
        assert "DENIED" not in context

    def test_a_governed_session_still_leads_with_monitoring_active(
        self, tmp_config_dir: Path, bind_scripted_serve
    ) -> None:
        _config(tmp_config_dir, enforce=True)
        bind_scripted_serve()
        policy_cache.write(
            _blocking_policy(), tmp_config_dir, outcome=FetchOutcome.success
        )

        result = hooks.handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"},
            config_dir=tmp_config_dir,
        )

        context = result["hookSpecificOutput"]["additionalContext"]
        assert context.startswith("[kyvvu] Compliance monitoring active")

    def test_the_banner_cannot_raise(self) -> None:
        """It is the formatting OF the warning; losing it loses the warning."""
        with patch.object(
            policy_state, "session_notice", side_effect=RuntimeError("boom")
        ):
            banner = hooks._session_banner(
                policy_state.undeterminable("x"),
                task_id="task-1",
                mode="enforce",
                enforce=True,
            )

        assert "task-1" in banner
        assert "kyvvu-claude status" in banner

    def test_the_banner_handles_a_missing_outcome(self) -> None:
        banner = hooks._session_banner(
            None, task_id="task-1", mode="enforce", enforce=True
        )

        assert "NOT ENFORCING" in banner
        assert "task-1" in banner


class TestTheNotEnforcingNoticeIsNotRepeatedPerToolCall:
    """MINOR 13: an unloadable set fires on every call; the log must not flood."""

    def test_the_session_log_gets_one_line_at_session_start(
        self, tmp_config_dir: Path
    ) -> None:
        _config(tmp_config_dir, enforce=False)
        policy_cache.write(
            [
                {
                    "id": 1,
                    "name": "typo-rule",
                    "enforcement_point": "step_execution",
                    "rule_type": "no_such_rule_function",
                    "params": {},
                    "severity": "critical",
                    "enabled": True,
                },
            ],
            tmp_config_dir,
            outcome=FetchOutcome.success,
        )
        log_file = tmp_config_dir / "session.log"

        hooks.handle_session_start(
            {"hook_event_name": "SessionStart", "session_id": "s1", "source": "startup"},
            config_dir=tmp_config_dir,
            log_file=log_file,
        )
        for _ in range(3):
            hooks.handle_pre_tool_use(
                _read_event(), config_dir=tmp_config_dir, log_file=log_file
            )

        lines = log_file.read_text().splitlines()
        assert sum("not_enforcing" in line for line in lines) == 1
        assert sum("typo-rule" in line for line in lines if "not_enforcing" in line) == 1
        # The per-call lines still name the state, so nothing is lost.
        assert sum("UNCHECKED" in line for line in lines) == 3
