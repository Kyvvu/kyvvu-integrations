"""Approval uses public interrupt answers for every graph execution mode."""
import pytest
from kyvvu_integration_tests.approval_regressions import check_runtime_approval


@pytest.mark.parametrize("mode", [
    "ainvoke", "astream", "sync-ainvoke", "native-first", "sandwich", "sandwich-fresh", "exit", "slow",
])
def test_approval_runtime(mode):
    check_runtime_approval(False, mode)


def test_invalid_second_answer_cannot_borrow_first_approval():
    from kyvvu_integration_tests.approval_regressions import check_rejected_answer_clears_previous_approval

    check_rejected_answer_clears_previous_approval(False)
