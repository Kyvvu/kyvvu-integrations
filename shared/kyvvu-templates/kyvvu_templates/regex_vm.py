"""A backtracking regex VM whose transitions share the event's step budget.

Python parses syntax and matches fixed-width character/anchor sequences. Repeats,
branches, captures and assertions run here, with no uninterruptible backtracking.
"""
from __future__ import annotations

import importlib
import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from kyvvu_templates import limits

# Isolate CPython's parser/compiler boundary here; supported on Python 3.11+.
_parser = importlib.import_module('re._parser')
_compiler = importlib.import_module('re._compiler')


@dataclass(frozen=True)
class Match:
    string: str
    spans: tuple[tuple[int, int], ...]
    groupindex: dict[str, int]

    def start(self) -> int:
        return self.spans[0][0]

    def end(self) -> int:
        return self.spans[0][1]

    def group(self, index: int | str = 0) -> str | None:
        if isinstance(index, str):
            if index not in self.groupindex:
                raise IndexError('no such group')
            index = self.groupindex[index]
        if index < 0:
            raise IndexError('no such group')
        start, end = self.spans[index]
        return None if start < 0 else self.string[start:end]

    def groups(self) -> tuple[str | None, ...]:
        return tuple(self.group(index) for index in range(1, len(self.spans)))


@dataclass(frozen=True)
class _Atom:
    pattern: re.Pattern[str]
    cost: int


# Instructions are immutable after compilation. All mutable state belongs to a run.
Code = tuple[tuple[str, Any], ...]
Captures = tuple[tuple[int, int], ...]


def _compile(tree: Any, flags: int, depth: int = 0) -> Code:
    limits.check_size(depth, limits.MAX_AST_DEPTH)
    code: list[tuple[str, Any]] = []
    atoms: list[Any] = []

    def flush_atoms() -> None:
        if atoms:
            part = _parser.SubPattern(tree.state, list(atoms))
            code.append(('ATOM', _Atom(_compiler.compile(part, flags), len(atoms))))
            atoms.clear()

    for op, arg in tree:
        name = str(op)
        if name in {'LITERAL', 'NOT_LITERAL', 'ANY', 'IN', 'AT', 'CATEGORY'}:
            atoms.append((op, arg))
            continue
        flush_atoms()
        if name == 'SUBPATTERN':
            group, add, remove, child = arg
            body = _compile(child, (flags | add) & ~remove, depth + 1)
            code.extend((('OPEN', group), *body, ('CLOSE', group)) if group else body)
        elif name == 'BRANCH':
            code.append(('BRANCH', tuple(_compile(child, flags, depth + 1) for child in arg[1])))
        elif name in {'MAX_REPEAT', 'MIN_REPEAT'}:
            low, high, child = arg
            body = _compile(child, flags, depth + 1)
            # Nonnullable repeats need no position marker for empty-loop detection.
            previous = -2 if child.getwidth()[0] else -1
            code.append(('REPEAT', (low, None if high == _parser.MAXREPEAT else high,
                                    body, name == 'MAX_REPEAT', previous)))
        elif name in {'ASSERT', 'ASSERT_NOT'}:
            direction, child = arg
            low, high = child.getwidth()
            if direction < 0 and low != high:
                raise re.error('look-behind requires fixed-width pattern')
            code.append(('ASSERT', (name == 'ASSERT', low if direction < 0 else 0,
                                    direction < 0, _compile(child, flags, depth + 1))))
        elif name in {'GROUPREF', 'GROUPREF_EXISTS'}:
            raise limits.BudgetError('Regex capture references are outside the bounded subset')
        else:
            raise limits.BudgetError(f'Regex operation {name} is outside the bounded subset')
    flush_atoms()
    return tuple(code)


def _run(code: Code, text: str, pos: int, captures: Captures, end: int | None = None, reject_empty: int = -1) -> tuple[int, Captures] | None:
    stack = [(code, pos, captures)]
    visited: set[tuple[Code, int]] = set()
    while stack:
        pending, pos, captures = stack.pop()
        limits.current().regex_tick(1 + len(pending) + len(captures))
        # Captures cannot affect control flow in this subset. The first path
        # to a state has Python's preferred captures; retries cannot help it.
        state = (pending, pos)
        if state in visited:
            continue
        visited.add(state)
        if not pending:
            if pos != reject_empty and (end is None or pos == end):
                return pos, captures
            continue
        (op, arg), rest = pending[0], pending[1:]
        if op == 'ATOM':
            limits.current().regex_tick(arg.cost)
            match = arg.pattern.match(text, pos)
            if match is not None:
                stack.append((rest, match.end(), captures))
        elif op in {'OPEN', 'CLOSE'}:
            spans = list(captures)
            spans[arg] = (pos, -1) if op == 'OPEN' else (spans[arg][0], pos)
            stack.append((rest, pos, tuple(spans)))
        elif op == 'BRANCH':
            # Charge every queued path before copying continuations, including
            # paths a successful first alternative will never pop.
            limits.current().regex_tick(sum(1 + len(body) + len(rest) for body in arg))
            stack.extend((body + rest, pos, captures) for body in reversed(arg))
        elif op == 'ASSERT':
            positive, width, behind, body = arg
            result = _run(body, text, pos - width, captures, pos if behind else None) if pos >= width else None
            if (result is not None) == positive:
                stack.append((rest, pos, result[1] if positive and result else captures))
        elif op == 'REPEAT':
            low, high, body, greedy, previous = arg
            choices = []
            if low == 0:
                choices.append((rest, pos, captures))
            if high != 0 and (pos != previous or low):
                again = ('REPEAT', (max(0, low - 1), None if high is None else high - 1, body, greedy, -2 if previous == -2 else pos))
                limits.current().regex_tick(1 + len(body) + len(rest))
                choices.append((body + (again,) + rest, pos, captures))
            stack.extend(choices if greedy else reversed(choices))
    return None


class Pattern:
    def __init__(self, pattern: str, flags: int) -> None:
        tree = _parser.parse(pattern, flags)
        self.code = _compile(tree, tree.state.flags)
        self.groups: int = tree.state.groups - 1
        self.groupindex: dict[str, int] = tree.state.groupdict

    def _match(self, text: str, start: int, end: int | None = None, *, reject_empty: bool = False) -> Match | None:
        captures = ((-1, -1),) * (self.groups + 1)
        result = _run(self.code, text, start, captures, end, start if reject_empty else -1)
        if result is None:
            return None
        stop, spans = result
        return Match(text, ((start, stop), *spans[1:]), self.groupindex)

    def _scan_budget(self, text: str) -> None:
        if self.code and self.code[0][0] == 'ATOM':
            # Fixed-width native prefixes contain no branching or repetition.
            # Charge their worst-case scan, including overlapping candidates.
            limits.current().regex_tick(2 * (len(text) + 1) * self.code[0][1].cost)

    def _candidate(self, text: str, start: int) -> int | None:
        if self.code and self.code[0][0] == 'ATOM':
            found = self.code[0][1].pattern.search(text, start)
            return found.start() if found is not None else None
        return start

    def search(self, text: str) -> Match | None:
        with limits.event_budget():
            self._scan_budget(text)
            start = 0
            while start <= len(text):
                candidate = self._candidate(text, start)
                if candidate is None:
                    return None
                match = self._match(text, candidate)
                if match is not None:
                    return match
                start = candidate + 1
            return None

    def fullmatch(self, text: str) -> Match | None:
        with limits.event_budget():
            return self._match(text, 0, len(text))

    def finditer(self, text: str) -> Iterator[Match]:
        with limits.event_budget():
            self._scan_budget(text)
            start = 0
            reject_empty = False
            while start <= len(text):
                candidate = self._candidate(text, start)
                if candidate is None:
                    return
                if candidate != start:
                    reject_empty = False
                start = candidate
                match = self._match(text, start, reject_empty=reject_empty)
                if match is None:
                    start += 1
                    reject_empty = False
                else:
                    yield match
                    reject_empty = match.end() == start
                    start = match.end()

    def sub(self, replacement: str, text: str, count: int = 0) -> str:
        if count < 0:
            return text
        template = _parser.parse_template(replacement, self)
        # Python 3.11 uses (group positions, literals); 3.12+ uses a flat list.
        if isinstance(template, tuple):
            groups, literals = template
            template = list(literals)
            for position, group in groups:
                template[position] = group
        parts: list[str] = []
        start = 0
        for index, match in enumerate(self.finditer(text), 1):
            parts.extend((text[start:match.start()], ''.join((match.group(part) or '') if isinstance(part, int) else part for part in template)))
            start = match.end()
            if count and index >= count:
                break
        parts.append(text[start:])
        return ''.join(parts)
