"""Published guidance agrees with the default severity effect."""

import re
from pathlib import Path

from kyvvu_engine import aggregation
from kyvvu_engine.schemas import Action


def test_documented_default_aggregator_effect_matches_the_engine() -> None:
    root = Path(__file__).resolve().parents[3]

    def states_effects(near_default: str) -> bool:
        only_critical_blocks = re.search(
            r"\bonly\b[^.!?\n]{0,80}\bcritical\b[^.!?\n]{0,80}\bblocks?\b",
            near_default,
        )
        full_mapping = (
            re.search(r"\bcritical\b[^.!?\n]{0,100}\bblocks?\b", near_default)
            and all(
                re.search(rf"\b{severity}\b[^.!?\n]{{0,100}}\bwarn(?:s|ing)?\b", near_default)
                for severity in ("low", "medium", "high")
            )
        )
        return bool(only_critical_blocks or full_mapping)

    documented = False
    for path in root.glob("*/*/docs/*.md"):
        text = re.sub(r"[`*_]", "", path.read_text(encoding="utf-8")).lower()
        if any(
            states_effects(text[max(0, mention.start() - 600):mention.end() + 800])
            for mention in re.finditer(r"default aggregat(?:or|ion)|aggregate_max", text)
        ):
            documented = True
            break

    assert documented, "Published docs must say that only critical blocks under the default aggregator"
    assert aggregation.severity_effect("critical") == Action.block
    assert aggregation.severity_effect("high") == Action.warn
