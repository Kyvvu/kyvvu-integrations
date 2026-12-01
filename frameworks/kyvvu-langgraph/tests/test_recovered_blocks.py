"""Drive the real host and engine for approval and recovery regressions."""
from kyvvu_integration_tests.recovery import check_fallback_block, check_scoped_approval, check_toolnode_block


def test_scoped_approval():
    check_scoped_approval(True)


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
