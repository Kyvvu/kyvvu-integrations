"""A default value that only a tool's body has is part of the arguments that policies see."""
import pytest
from kyvvu_integration_tests.enforcement import (
    check_body_default, check_different_body_defaults, check_input_without_body_defaults,
)

both_modes = pytest.mark.parametrize("async_call", [False, True], ids=["invoke", "ainvoke"])


@both_modes
def test_a_default_of_run_is_checked(async_call):
    check_body_default(False, async_call)


def test_a_default_of_arun_is_checked():
    check_body_default(False, True, body="_arun")


@both_modes
def test_a_tool_without_such_defaults_records_the_same_input(async_call):
    check_input_without_body_defaults(False, async_call)


@both_modes
def test_different_sync_and_async_defaults_are_refused(async_call):
    check_different_body_defaults(False, async_call)
