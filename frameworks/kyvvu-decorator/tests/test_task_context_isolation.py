"""Every decorator integration test starts and finishes with a fresh task context."""

import pytest

from kyvvu._task_context import _active_tools, _current_task_id


@pytest.fixture(scope="module", autouse=True)
def context_left_by_an_earlier_module():
    """Model context inherited by the first test in a worker."""
    task_token = _current_task_id.set("previous-module-task")
    tools_token = _active_tools.set((("previous-tool", "previous-run"),))
    yield
    try:
        _assert_fresh_task_context()
    finally:
        _active_tools.reset(tools_token)
        _current_task_id.reset(task_token)


def _assert_fresh_task_context():
    assert _current_task_id.get() is None
    assert _active_tools.get() == ()


def test_first_test_starts_without_context_from_an_earlier_module():
    starting_context = (
        _current_task_id.get(),
        _active_tools.get(),
    )
    _current_task_id.set("unfinished-task")
    _active_tools.set((("running-tool", "current-run"),))
    assert starting_context == (None, ())


def test_next_test_starts_without_context_from_the_previous_test():
    _assert_fresh_task_context()
