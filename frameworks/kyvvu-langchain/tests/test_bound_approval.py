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
