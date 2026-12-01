"""Bound message content without removing request metadata used by policies."""
from copy import deepcopy
from typing import Any

from kyvvu_engine import to_ijson_capture
from kyvvu_templates.limits import BudgetError, MAX_INPUT, data_size


def bound_context(context: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    context = deepcopy(context)
    truncated: list[str] = []

    def bound_field(parent: dict[str, Any], field: str, path: str) -> None:
        if field not in parent:
            return
        try:
            data_size(parent[field], 2000)
        except BudgetError:
            bounded = to_ijson_capture(
                parent[field], truncate=True, max_collection_items=8, max_dict_items=16,
                max_recursion_depth=6, max_string_length=2000,
            )
            if bounded != parent[field]:
                parent[field] = bounded
                truncated.append(path)

    for i, message in enumerate(context.get('messages', [])):
        for j, part in enumerate(message.get('parts', [])):
            bound_field(part, 'content', f'messages.{i}.parts.{j}.content')
    for field in ('prompt', 'result', 'error'):
        bound_field(context, field, field)
    # Tool arguments, names, definitions, settings and request parameters are
    # never shortened. If those (or message structure) exceed the budget, deny.
    data_size(context, MAX_INPUT)
    return context, truncated
