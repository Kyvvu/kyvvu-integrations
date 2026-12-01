"""Resource limits shared by loading, expressions and event mapping.

Sizes count string characters and container entries, including repeated aliases.
An event owns its counters; nested rendering shares them through a ContextVar.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

MAX_TEMPLATE = 1_048_576
MAX_INPUT = 1_048_576
MAX_OUTPUT = 262_144
MAX_ALLOCATIONS = 8_388_608
MAX_DEPTH = 128
MAX_EXPRESSION = 16_384
MAX_AST_NODES = 1024
MAX_AST_DEPTH = 48
MAX_ITERATIONS = 10_000
MAX_COMPREHENSION = 1000
MAX_COLLECTION = 1000
MAX_OPERATIONS = 50_000
MAX_PATTERN = 4096
MAX_REPEAT_EXPANSION = 10_000
MAX_REGEX_STEPS = 4_194_304


class BudgetError(ValueError):
    """Mapping cannot continue within its resource budget."""


def check_size(size: int, maximum: int = MAX_OUTPUT) -> None:
    if size > maximum:
        raise BudgetError('Template size budget exceeded')


def data_size(value: Any, maximum: int = MAX_OUTPUT) -> int:
    """Bound traversal, depth and expanded size; reject cycles, allow aliases."""
    size = 0
    active: set[int] = set()

    def visit(item: Any, depth: int) -> None:
        nonlocal size
        if depth > MAX_DEPTH:
            raise BudgetError('Template data depth budget exceeded')
        size += len(item) if isinstance(item, str) else 1
        check_size(size, maximum)
        if isinstance(item, (dict, list, tuple, set)):
            if id(item) in active:
                raise BudgetError('Template data cycle rejected')
            active.add(id(item))
            children = (part for pair in item.items() for part in pair) if isinstance(item, dict) else iter(item)
            for child in children:
                visit(child, depth + 1)
            active.remove(id(item))

    visit(value, 0)
    return size


@dataclass
class Budget:
    operations: int = 0
    iterations: int = 0
    allocations: int = 0
    regex_steps: int = 0

    def tick(self, *, iteration: bool = False) -> None:
        self.operations += 1
        self.iterations += int(iteration)
        if self.operations > MAX_OPERATIONS or self.iterations > MAX_ITERATIONS:
            raise BudgetError('Template event evaluation budget exceeded')

    def regex_tick(self, steps: int = 1) -> None:
        self.regex_steps += steps
        if self.regex_steps > MAX_REGEX_STEPS:
            raise BudgetError('Template regex step budget exceeded')

    def result(self, value: Any) -> Any:
        self.allocations += data_size(value)
        check_size(self.allocations, MAX_ALLOCATIONS)
        return value


_CURRENT: ContextVar[Budget | None] = ContextVar('template_budget', default=None)


def current() -> Budget:
    budget = _CURRENT.get()
    if budget is None:
        raise RuntimeError('Expression evaluation requires an event budget')
    return budget


@contextmanager
def event_budget() -> Iterator[Budget]:
    existing = _CURRENT.get()
    if existing is not None:
        yield existing
        return
    budget = Budget()
    token = _CURRENT.set(budget)
    try:
        yield budget
    finally:
        _CURRENT.reset(token)
