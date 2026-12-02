"""The policy sees validated arguments of the real tool."""
import pytest
from kyvvu_integration_tests.enforcement import check_validator


@pytest.mark.parametrize('async_call', [False, True])
def test_validator_cannot_replace_authorized_arguments(async_call):
    check_validator(False, async_call)
