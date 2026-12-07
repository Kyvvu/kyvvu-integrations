"""Identical approval text cannot transfer permission between graph branches."""
import pytest
from kyvvu_integration_tests.enforcement import check_parallel_approval


@pytest.mark.parametrize('mode', ['parallel', 'send', 'subgraph', 'sequential', 'interleaved',
                                  'nested', 'parallel-valid', 'send-valid', 'subgraph-valid'])
def test_bound_approval(mode):
    check_parallel_approval(False, mode)


def test_recovered_block():
    from kyvvu_integration_tests.recovery import check_fallback_block
    check_fallback_block(False)


@pytest.mark.parametrize('window', [None, 1])
def test_parallel_approval_with_overlapping_validation(window):
    from kyvvu import KyvvuBlockedError

    def run():
        check_parallel_approval(
            False, 'parallel-valid', synchronize_validation=True, approval_window=window,
        )

    if window is None:
        run()
    else:
        # The window counts all task history, including sibling open intents.
        with pytest.raises(KyvvuBlockedError, match='resource approval'):
            run()
