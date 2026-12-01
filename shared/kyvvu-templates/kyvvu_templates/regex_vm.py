"""A backtracking regex VM whose transitions share the event's step budget.

Python parses syntax and matches fixed-width character/anchor sequences. Repeats,
branches, captures and assertions run here, with no uninterruptible backtracking.
"""
from __future__ import annotations

import importlib
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, NoReturn

from kyvvu_templates import limits


def _private_api() -> tuple[Any, Any]:
    # Load lazily so even missing private modules produce a template error.
    return importlib.import_module('re._parser'), importlib.import_module('re._compiler')


def _compatibility_error(exc: Exception) -> NoReturn:
    # schema imports this module; resolve the public error only at use time.
    from kyvvu_templates.schema import TemplateError

    raise TemplateError('Python regex parser/compiler incompatibility') from exc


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
@dataclass(frozen=True)
class _Instruction:
    op: str = field(compare=False)
    arg: Any = field(compare=False)
    # Static instructions use identity. Dynamic repeat keys contain only scalars
    # and the identity of their compiled body, never nested instruction trees.
    key: object = field(default_factory=object)


Code = tuple[_Instruction, ...]
Captures = tuple[tuple[int, int], ...]


def _compile(tree: Any, flags: int, depth: int = 0) -> Code:
    limits.check_size(depth, limits.MAX_AST_DEPTH)
    _parser, _compiler = _private_api()
    code: list[_Instruction] = []
    atoms: list[Any] = []

    def flush_atoms() -> None:
        if atoms:
            state = _parser.State()
            state.flags = flags
            part = _parser.SubPattern(state, list(atoms))
            cost = sum(len(arg) if str(op) == 'IN' else 1 for op, arg in atoms)
            compiled = _compiler.compile(part, flags)
            if not isinstance(compiled, re.Pattern):
                raise TypeError('Unknown compiled atom shape')
            code.append(_Instruction('ATOM', _Atom(compiled, cost)))
            atoms.clear()

    for op, arg in tree:
        name = str(op)
        if name in {'LITERAL', 'NOT_LITERAL', 'ANY', 'IN', 'AT', 'CATEGORY', 'FAILURE', 'SUCCESS'}:
            atoms.append((op, arg))
            continue
        flush_atoms()
        if name == 'SUBPATTERN':
            group, add, remove, child = arg
            exclusive = int(re.ASCII | re.UNICODE | re.LOCALE)
            scoped = flags & ~exclusive if add & exclusive else flags
            body = _compile(child, (scoped | add) & ~remove, depth + 1)
            code.extend((_Instruction('OPEN', group), *body, _Instruction('CLOSE', group)) if group else body)
        elif name == 'BRANCH':
            code.append(_Instruction('BRANCH', tuple(_compile(child, flags, depth + 1) for child in arg[1])))
        elif name in {'MAX_REPEAT', 'MIN_REPEAT'}:
            low, high, child = arg
            body = _compile(child, flags, depth + 1)
            # Nonnullable repeats need no position marker for empty-loop detection.
            previous = -2 if child.getwidth()[0] else -1
            code.append(_Instruction('REPEAT', (low, None if high == _parser.MAXREPEAT else high,
                                    body, name == 'MAX_REPEAT', previous)))
        elif name in {'ASSERT', 'ASSERT_NOT'}:
            direction, child = arg
            low, high = child.getwidth()
            if direction < 0 and low != high:
                raise re.error('look-behind requires fixed-width pattern')
            code.append(_Instruction('ASSERT', (name == 'ASSERT', low if direction < 0 else 0,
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
        instruction, rest = pending[0], pending[1:]
        op, arg = instruction.op, instruction.arg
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
                remaining = max(0, low - 1)
                maximum = None if high is None else high - 1
                # Python permits an optional iteration after a required empty
                # iteration, preserving its captures while trying consuming paths.
                marker = -2 if previous == -2 else (-1 if low else pos)
                again = _Instruction('REPEAT', (remaining, maximum, body, greedy, marker),
                                     (remaining, maximum, id(body), greedy, marker))
                limits.current().regex_tick(1 + len(body) + len(rest))
                choices.append((body + (again,) + rest, pos, captures))
            stack.extend(choices if greedy else reversed(choices))
    return None


class Pattern:
    def __init__(self, pattern: str, flags: int) -> None:
        try:
            parser, compiler = _private_api()
            tree = parser.parse(pattern, flags)
            self.code = _compile(tree, tree.state.flags)
            self._prefix: _Atom | None = self.code[0].arg if self.code and self.code[0].op == 'ATOM' else None
            # Mirror Python's INFO charset filter, even through capturing groups.
            # Its global-mode behavior can differ from scoped atom matching.
            charset = compiler._get_charset_prefix(tree, tree.state.flags)
            if charset is not None:
                state = parser.State()
                state.flags = tree.state.flags
                part = parser.SubPattern(state, [(parser.IN, charset)])
                compiled = compiler.compile(part, state.flags)
                if not isinstance(compiled, re.Pattern):
                    raise TypeError('Unknown compiled prefix shape')
                self._prefix = _Atom(compiled, len(charset))
            self.groups: int = tree.state.groups - 1
            self.groupindex: dict[str, int] = tree.state.groupdict
        except (limits.BudgetError, re.error):
            raise
        except (ImportError, AttributeError, TypeError, ValueError, IndexError, KeyError) as exc:
            _compatibility_error(exc)

    def _match(self, text: str, start: int, end: int | None = None, *, reject_empty: bool = False) -> Match | None:
        captures = ((-1, -1),) * (self.groups + 1)
        result = _run(self.code, text, start, captures, end, start if reject_empty else -1)
        if result is None:
            return None
        stop, spans = result
        return Match(text, ((start, stop), *spans[1:]), self.groupindex)

    def _scan_budget(self, text: str) -> None:
        if self._prefix is not None:
            # Fixed-width native prefixes contain no branching or repetition.
            # Charge their worst-case scan, including overlapping candidates.
            limits.current().regex_tick(2 * (len(text) + 1) * self._prefix.cost)

    def _candidate(self, text: str, start: int) -> int | None:
        if self._prefix is not None:
            found = self._prefix.pattern.search(text, start)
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
        template = self._replacement(replacement)
        parts: list[str] = []
        start = 0
        for index, match in enumerate(self.finditer(text), 1):
            parts.extend((text[start:match.start()], ''.join((match.group(part) or '') if isinstance(part, int) else part for part in template)))
            start = match.end()
            if count and index >= count:
                break
        parts.append(text[start:])
        return ''.join(parts)

    def _replacement(self, replacement: str) -> list[str | int]:
        try:
            parser, _ = _private_api()
            template = parser.parse_template(replacement, self)
            # Python 3.11 uses (group positions, literals); 3.12+ a flat list.
            if isinstance(template, tuple):
                groups, literals = template
                template = list(literals)
                for position, group in groups:
                    template[position] = group
            if not isinstance(template, list) or not all(isinstance(part, (str, int)) for part in template):
                raise TypeError('Unknown replacement template shape')
            return list(template)
        except re.error:
            raise
        except (ImportError, AttributeError, TypeError, ValueError, IndexError, KeyError) as exc:
            _compatibility_error(exc)
