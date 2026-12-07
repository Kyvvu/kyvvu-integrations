"""The policy sees validated arguments of the real tool."""
import pytest
from kyvvu_integration_tests.enforcement import check_validator


@pytest.mark.parametrize('async_call', [False, True])
def test_validator_cannot_replace_authorized_arguments(async_call):
    check_validator(False, async_call)


@pytest.mark.parametrize('model_ids', [False, True])
def test_parallel_children_have_distinct_call_ids(model_ids):
    from kyvvu_integration_tests.enforcement import check_parallel_call_ids
    check_parallel_call_ids(False, model_ids)


@pytest.mark.parametrize('async_call', [False, True])
def test_oversized_final_arguments(async_call):
    check_validator(False, async_call, oversized=True)


def test_validated_approval_window():
    from kyvvu_integration_tests.enforcement import check_validated_approval_window
    check_validated_approval_window(False)
