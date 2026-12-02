"""Resource limits shared by loading, expressions and event mapping.

Sizes count UTF-8 bytes and container entries, including repeated aliases.
An event owns its counters; nested rendering shares them through a ContextVar.
"""
from __future__ import annotations

import logging
from collections.abc import ItemsView, Iterator, KeysView, ValuesView
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

MAX_TEMPLATE = 1_048_576
MAX_OUTPUT = 262_144
MAX_ALLOCATIONS = 8_388_608
MAX_DEPTH = 128
MAX_EXPRESSION = 16_384
MAX_AST_NODES = 1024
MAX_AST_DEPTH = 48
MAX_INTEGER_BITS = 8192
MAX_ITERATIONS = 10_000
MAX_OPERATIONS = 50_000
MAX_PATTERN = 4096
MAX_REPEAT_EXPANSION = 10_000
MAX_REGEX_STEPS = 4_194_304
WORK_PER_BYTE = 1024
ALLOCATION_PER_BYTE = 256


class MappingError(ValueError):
    """An event could not be mapped; governed dispatch must stop."""


class BudgetError(MappingError):
    """Mapping cannot continue within its resource budget."""


@contextmanager
def mapping_errors() -> Iterator[None]:
    """Keep mapper faults distinct from policy/platform unavailability."""
    try:
        yield
    except MappingError:
        raise
    except Exception as exc:
        logging.getLogger(__name__).warning("Template mapping failed: %s: %s", type(exc).__name__, exc)
        raise MappingError(f"{type(exc).__name__}: {exc}") from exc


def require_policy_payload(input_data: Any, properties: dict[str, Any]) -> None:
    """Authorize full payloads only; truncated trace copies are not policy inputs.

    Policy payloads share the mapping output budget. A marker means mapping
    already discarded data, even when the remaining copy fits that budget.
    """
    if properties.get('template_truncation'):
        raise BudgetError('Full policy payload exceeds the evaluation budget')
    data_size({'input': input_data, 'properties': properties})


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
        if isinstance(item, int) and item.bit_length() > MAX_INTEGER_BITS:
            raise BudgetError('Template integer size budget exceeded')
        size += 1 + (len(item.encode("utf-8", errors="surrogatepass")) if isinstance(item, str)
                     else (item.bit_length() + 7) // 8 if isinstance(item, int) else 0)
        check_size(size, maximum)
        if isinstance(item, (dict, list, tuple, set, KeysView, ValuesView, ItemsView)):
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
    input_size: int = 0
    operations: int = 0
    iterations: int = 0
    allocations: int = 0
    regex_steps: int = 0

    @property
    def work_limit(self) -> int:
        return MAX_REGEX_STEPS + WORK_PER_BYTE * self.input_size

    @property
    def allocation_limit(self) -> int:
        return MAX_ALLOCATIONS + ALLOCATION_PER_BYTE * self.input_size

    def check_work(self) -> None:
        if self.operations + self.regex_steps + self.allocations > self.work_limit:
            raise BudgetError('Template event work budget exceeded')

    def check_allocation(self, size: int) -> None:
        check_size(size, self.allocation_limit - self.allocations)

    def tick(self, *, iteration: bool = False) -> None:
        self.operations += 1
        self.iterations += int(iteration)
        if (self.operations > MAX_OPERATIONS + WORK_PER_BYTE * self.input_size
                or self.iterations > MAX_ITERATIONS + WORK_PER_BYTE * self.input_size):
            raise BudgetError('Template event evaluation budget exceeded')
        self.check_work()

    def regex_tick(self, steps: int = 1) -> None:
        self.regex_steps += steps
        if self.regex_steps > self.work_limit:
            raise BudgetError('Template regex step budget exceeded')
        self.check_work()

    def allocate(self, size: int) -> None:
        self.check_allocation(size)
        self.allocations += size
        self.check_work()

    def result(self, value: Any) -> Any:
        self.allocate(data_size(value, self.allocation_limit - self.allocations))
        return value


_CURRENT: ContextVar[Budget | None] = ContextVar('template_budget', default=None)


def current() -> Budget:
    budget = _CURRENT.get()
    if budget is None:
        raise RuntimeError('Expression evaluation requires an event budget')
    return budget


def stringify(value: Any = "") -> str:
    """Charge representation expansion and decimal conversion before str()."""
    budget = current()

    def charge(item: Any) -> None:
        if isinstance(item, int):
            budget.allocate(max(1, item.bit_length()) ** 2)
        elif isinstance(item, dict):
            for key, child in item.items():
                charge(key)
                charge(child)
        elif isinstance(item, (list, tuple, set)):
            for child in item:
                charge(child)
        elif type(item) not in (str, float, complex, bool, type(None), type(Ellipsis)):
            if not any(item is conversion for conversion in (str, int, bool, dict, list)):
                raise MappingError('Unsupported template string representation')

    # Bounds depth/cycles before recursion. Escaping and punctuation expand
    # JSON-like representations by a constant factor.
    budget.allocate(8 * data_size(value, budget.allocation_limit))
    charge(value)
    return str(value)


@contextmanager
def event_budget(input_size: int = 0, *, context: Any = None) -> Iterator[Budget]:
    existing = _CURRENT.get()
    if existing is not None:
        existing.input_size = max(existing.input_size, input_size)
        yield existing
        return
    if context is not None:
        input_size = max(input_size, data_size(context, 2**63 - 1))
    budget = Budget(input_size=input_size)
    token = _CURRENT.set(budget)
    try:
        yield budget
    finally:
        _CURRENT.reset(token)
