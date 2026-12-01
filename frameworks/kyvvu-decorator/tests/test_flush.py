"""``kv.flush()`` and ``kv.report_status()`` delegate to the runner (#570)."""
from __future__ import annotations

from kyvvu import Kyvvu
from kyvvu_engine import KyvvuSettings


def _kv() -> Kyvvu:
    return Kyvvu(
        agent_id="agent_x",
        settings=KyvvuSettings(policies=[], log_location="none"),
    )


def test_flush_before_any_use_is_true_and_starts_no_runner() -> None:
    kv = _kv()
    assert kv.flush(timeout=0.1) is True
    assert kv.report_status() is None
    assert kv._runner is None


def test_flush_after_use_reports_an_empty_queue() -> None:
    kv = _kv()
    _ = kv.runner
    assert kv.flush(timeout=0.1) is True
    status = kv.report_status()
    assert status is not None
    assert (status.queued, status.dropped, status.capacity) == (0, 0, 1000)
