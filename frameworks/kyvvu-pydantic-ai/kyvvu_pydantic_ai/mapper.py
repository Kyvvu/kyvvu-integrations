"""Capture host payloads; the replaceable template owns their AAG meaning."""
from pathlib import Path
from typing import Any

from kyvvu_engine import Behavior
from kyvvu_templates import BehaviorTemplate

from .templates import template


class Mapper:
    def __init__(self, path: str | Path | None = None) -> None:
        self.template = BehaviorTemplate.from_path(path or str(template))

    def capture(self, context: dict[str, Any], **envelope: Any) -> Behavior:
        return self.template.capture(context, **envelope)
