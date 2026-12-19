"""Task context isolation applies to every decorator integration test module."""

import pytest

from kyvvu._task_context import _active_tools, _current_task_id


@pytest.fixture(scope="module", autouse=True)
def task_context_inherited_by_another_module():
    task_token = _current_task_id.set("task-from-another-module")
    tools_token = _active_tools.set((("other-tool", "other-run"),))
    yield
    try:
        assert _current_task_id.get() is None
        assert _active_tools.get() == ()
    finally:
        _active_tools.reset(tools_token)
        _current_task_id.reset(task_token)


def test_other_module_starts_without_inherited_task_context():
    assert _current_task_id.get() is None
    assert _active_tools.get() == ()
    _current_task_id.set("task-left-open-in-other-module")
    _active_tools.set((("tool-left-running", "run-left-open"),))
