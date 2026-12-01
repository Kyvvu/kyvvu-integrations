"""Drive the real host and engine for approval and recovery regressions."""
from kyvvu_integration_tests.recovery import check_fallback_block, check_scoped_approval, check_toolnode_block
import pytest
from kyvvu_integration_tests.recovery import check_changed_approval


def test_scoped_approval():
    check_scoped_approval(True)


def test_replayed_approval_stays_bound_to_one_call():
    check_scoped_approval(True, replay=True)


def test_recovered_block():
    check_fallback_block(True)


def test_toolnode_recovered_block():
    check_toolnode_block()


def test_recovered_gate_block():
    from kyvvu_integration_tests.recovery import check_recovered_gate_block

    check_recovered_gate_block(True)


def test_sibling_cannot_consume_approval():
    from kyvvu_integration_tests.recovery import check_sibling_cannot_consume_approval

    check_sibling_cannot_consume_approval(True)


def test_two_approvals_in_one_checkpointed_node():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(True, fresh_handler=False)


def test_pending_approval_resumed_with_fresh_handler():
    from kyvvu_integration_tests.recovery import check_replayed_approval

    check_replayed_approval(True, fresh_handler=True)


@pytest.mark.parametrize("change", ["both", "name", "question", "call", "native"])
@pytest.mark.parametrize("fresh_handler", [False, True])
def test_checkpoint_answer_is_bound_to_original_request(change, fresh_handler):
    check_changed_approval(True, change=change, fresh_handler=fresh_handler)
