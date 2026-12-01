"""Compile a bounded subset of Python regex syntax for the counted VM."""
from __future__ import annotations

import re
from functools import lru_cache

from kyvvu_templates import limits
from kyvvu_templates.regex_vm import Pattern

_REPEATS = re.compile(r'\{(?:(\d+)(?:,(\d*))?|,(\d+))\}')


@lru_cache(maxsize=128)
def compile_pattern(pattern: str, flags: int = 0) -> Pattern:
    """Bound Python regex parsing and compile the counted subset.

    Conservatively multiply all numeric repeats, even in separate branches.
    Matching counts VM transitions; compilation bounds repeat expansion.
    """
    limits.check_size(len(pattern), limits.MAX_PATTERN)
    allowed_flags = re.ASCII | re.IGNORECASE | re.LOCALE | re.MULTILINE | re.DOTALL | re.UNICODE | re.VERBOSE
    if flags & ~int(allowed_flags):
        raise limits.BudgetError('Unsupported regex flags')
    expansion = 1
    for match in _REPEATS.finditer(pattern):
        expansion *= max(1, int(match[3] or match[2] or match[1]))
        limits.check_size(expansion, limits.MAX_REPEAT_EXPANSION)
    try:
        re.compile(pattern, flags)
        return Pattern(pattern, flags)
    except (RecursionError, OverflowError) as exc:
        raise limits.BudgetError('Regex compilation budget exceeded') from exc
