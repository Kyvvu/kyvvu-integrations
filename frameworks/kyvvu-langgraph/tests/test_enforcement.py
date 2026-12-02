"""Inherited enforcement must hold in the LangGraph handler too."""
import pytest
from kyvvu_integration_tests.enforcement import check_validator, check_parallel_approval
from kyvvu_integration_tests.recovery import check_fallback_block, check_toolnode_block


@pytest.mark.parametrize('async_call', [False, True])
def test_final_arguments(async_call):
    check_validator(True, async_call)


@pytest.mark.parametrize('mode', ['parallel', 'send', 'subgraph', 'sequential', 'interleaved',
                                  'parallel-valid', 'send-valid', 'subgraph-valid'])
def test_bound_approval(mode):
    check_parallel_approval(True, mode)


def test_recovered_block():
    check_fallback_block(True)
    check_toolnode_block()
