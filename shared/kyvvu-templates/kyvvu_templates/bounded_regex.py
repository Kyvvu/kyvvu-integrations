"""Bound compilation separately from the regex engine's execution timeout."""
from __future__ import annotations

import re
from functools import lru_cache

import regex

from kyvvu_templates import limits

_REPEATS = re.compile(r'\{(?:(\d+)(?:,(\d*))?|,(\d+))\}')


@lru_cache(maxsize=128)
def compile_pattern(pattern: str, flags: int = 0) -> regex.Pattern[str]:
    """Keep Python regex syntax and cap the engine's repeat expansion.

    Conservatively multiply all numeric repeats, even in separate branches.
    Regex timeouts cover execution, but cannot interrupt pattern compilation.
    """
    limits.check_size(len(pattern), limits.MAX_PATTERN)
    allowed_flags = re.ASCII | re.IGNORECASE | re.LOCALE | re.MULTILINE | re.DOTALL | re.UNICODE | re.VERBOSE
    if flags & ~int(allowed_flags):
        raise limits.BudgetError('Unsupported regex flags')
    translated_flags = flags & ~int(re.ASCII)
    if flags & re.ASCII:
        translated_flags |= regex.ASCII
    expansion = 1
    for match in _REPEATS.finditer(pattern):
        expansion *= max(1, int(match[3] or match[2] or match[1]))
        limits.check_size(expansion, limits.MAX_REPEAT_EXPANSION)
    try:
        re.compile(pattern, flags)
        return regex.compile(pattern, translated_flags | regex.VERSION0, cache_pattern=False)
    except (RecursionError, OverflowError) as exc:
        raise limits.BudgetError('Regex compilation budget exceeded') from exc
