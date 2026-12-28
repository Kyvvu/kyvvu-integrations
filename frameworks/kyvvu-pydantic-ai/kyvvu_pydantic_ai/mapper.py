"""Capture host payloads; the replaceable template owns their AAG meaning."""
from pathlib import Path
from typing import Any

from kyvvu_engine import Behavior, to_ijson_capture
from kyvvu_templates import BehaviorTemplate

from .templates import template


class Mapper:
    def __init__(self, path: str | Path | None = None) -> None:
        self.template = BehaviorTemplate.from_path(path or str(template))

    def capture(self, context: dict[str, Any], **envelope: Any) -> Behavior:
        if 'args' in context:
            # Validated arguments can be any Python object, and the template reads them as text.
            context = {**context, 'args': to_ijson_capture(context['args'])}
        return self.template.capture(context, **envelope)
