"""The decorator trial owns its opt-in marker writes."""
from datetime import datetime, timezone

def test_the_marker_keeps_the_first_block_not_the_latest(monkeypatch, tmp_path):
    """``first_block_at`` is set once and never moved by a later blocking run."""
    from kyvvu import trial_marker

    monkeypatch.setattr(trial_marker, "_MARKER_DIR", tmp_path)
    monkeypatch.setattr(trial_marker, "_MARKER_FILE", tmp_path / "try-marker.json")

    class _Clock:
        """A datetime stand-in whose now() advances an hour per call."""

        calls = 0

        @classmethod
        def now(cls, tz=None):
            cls.calls += 1
            return datetime(2026, 1, 1, cls.calls, 0, tzinfo=timezone.utc)

    monkeypatch.setattr(trial_marker, "datetime", _Clock)

    trial_marker.record_run(
        policy_source="example", decisions={"block": 1}, blocked=True
    )
    first = trial_marker.read_marker()["first_block_at"]
    assert first.startswith("2026-01-01T01:00")

    trial_marker.record_run(
        policy_source="example", decisions={"block": 1}, blocked=True
    )
    later = trial_marker.read_marker()
    assert later["last_run_at"].startswith("2026-01-01T02:00")
    assert later["first_block_at"] == first


def test_a_run_that_never_blocked_records_no_first_block(monkeypatch, tmp_path):
    """The key is absent rather than fabricated when nothing was blocked."""
    from kyvvu import trial_marker

    monkeypatch.setattr(trial_marker, "_MARKER_DIR", tmp_path)
    monkeypatch.setattr(trial_marker, "_MARKER_FILE", tmp_path / "try-marker.json")

    trial_marker.record_run(
        policy_source="example", decisions={"allow": 3}, blocked=False
    )
    assert "first_block_at" not in trial_marker.read_marker()


