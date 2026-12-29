"""Load the shared AAG checker and isolate decorator integration task state for handler tests."""

from __future__ import annotations

import sys
from importlib.util import find_spec
from pathlib import Path

import pytest
from kyvvu._task_context import _active_tools, _current_task_id

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

# The middleware extra is optional, and other packages collect this suite without it.
collect_ignore = [] if find_spec("langchain") else [
    "test_middleware.py", "test_middleware_conformance.py", "test_middleware_platform.py", "test_tracing.py",
]


@pytest.fixture(autouse=True)
def fresh_task_context() -> None:
    _current_task_id.set(None)
    _active_tools.set(())
    yield
    _current_task_id.set(None)
    _active_tools.set(())
