"""The client delegates template environment configuration to engine settings."""

from __future__ import annotations

import re
from pathlib import Path


def test_client_does_not_read_template_location_directly_from_environment() -> None:
    root = Path(__file__).resolve().parents[3]
    source = root / "frameworks/kyvvu-decorator/kyvvu"
    lines = [line for path in source.rglob("*.py") for line in path.read_text().splitlines()]
    direct_reads = [
        line for line in lines
        if re.search(r"\bos\.(?:getenv|environ(?:\.get|\[))\s*\(?\s*['\"]KV_TEMPLATE_LOCATION", line)
    ]
    assert direct_reads == []
