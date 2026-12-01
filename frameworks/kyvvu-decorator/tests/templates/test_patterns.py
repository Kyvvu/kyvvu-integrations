"""Validation tests for agent pattern template files.

Discovers all .pattern.yaml files in docs/templates/,
parses them, loads them as BehaviorTemplate instances, and validates that
every rule uses valid kind and verb values from the vocabulary.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from kyvvu_templates import BehaviorTemplate

# Valid values from the v0.05 vocabulary (kyvvu_engine.schemas)
VALID_STEP_TYPES = {
    "task.start",
    "task.end",
    "task.error",
    "task.idle",
    "step.resource",
    "step.message",
    "step.self",
    "step.model",
    "step.credential",
    "step.exec",
    "step.gate",
    "step.unknown",
}

VALID_VERBS = {"GET", "POST", "PATCH", "DELETE"}

PATTERNS_DIR = Path(__file__).resolve().parents[4] / "frameworks/kyvvu-decorator/docs/templates"


def _discover_pattern_files() -> list[Path]:
    """Find all .pattern.yaml files in the patterns directory."""
    return sorted(PATTERNS_DIR.glob("*.pattern.yaml"))


def _pattern_ids() -> list[str]:
    """Return pattern file stems for test parametrization."""
    return [p.stem for p in _discover_pattern_files()]


class TestPatternDiscovery:
    def test_patterns_directory_exists(self) -> None:
        assert PATTERNS_DIR.is_dir(), f"Patterns directory not found: {PATTERNS_DIR}"

    def test_at_least_four_patterns(self) -> None:
        patterns = _discover_pattern_files()
        assert len(patterns) >= 4, f"Expected at least 4 pattern files, found {len(patterns)}"


class TestPatternValidation:
    @pytest.fixture(params=_discover_pattern_files(), ids=_pattern_ids())
    def pattern_path(self, request: pytest.FixtureRequest) -> Path:
        return request.param  # type: ignore[no-any-return]

    def test_valid_yaml(self, pattern_path: Path) -> None:
        """Pattern file is valid YAML with a mapping root."""
        with pattern_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        assert isinstance(data, dict), f"{pattern_path.name}: root must be a mapping"

    def test_has_required_keys(self, pattern_path: Path) -> None:
        """Pattern file has name, version, and rules keys."""
        with pattern_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        assert "name" in data, f"{pattern_path.name}: missing 'name'"
        assert "rules" in data, f"{pattern_path.name}: missing 'rules'"
        assert isinstance(data["rules"], list), f"{pattern_path.name}: 'rules' must be a list"

    def test_loads_as_behavior_template(self, pattern_path: Path) -> None:
        """Pattern file loads as a valid BehaviorTemplate."""
        t = BehaviorTemplate.from_path(pattern_path)
        assert isinstance(t, BehaviorTemplate)
        assert len(t.rules) > 0

    def test_valid_step_types(self, pattern_path: Path) -> None:
        """Every rule's behavior.kind is a valid vocabulary entry."""
        with pattern_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        for rule in data["rules"]:
            behavior = rule.get("behavior", {})
            kind = behavior.get("kind")
            if kind:
                # kind might contain {{ }} interpolation -- skip those
                if "{{" not in kind:
                    assert kind in VALID_STEP_TYPES, (
                        f"{pattern_path.name} rule '{rule.get('id', '?')}': invalid kind '{kind}'"
                    )

    def test_no_derived_granularity_key(self, pattern_path: Path) -> None:
        """Every behavior block contains only accepted constructor fields.

        ``Behavior`` forbids extra keys, so shipped rules must produce match
        results that its constructor accepts.
        """
        with pattern_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        for rule in data["rules"]:
            behavior = rule.get("behavior", {})
            for key in ("scope", "granularity"):
                assert key not in behavior, (
                    f"{pattern_path.name} rule '{rule.get('id', '?')}': "
                    f"'{key}' is not a Behavior field"
                )

    def test_valid_verbs(self, pattern_path: Path) -> None:
        """Every rule's behavior.verb (if present) is a valid HTTP verb."""
        with pattern_path.open("r", encoding="utf-8") as f:
            data = yaml.safe_load(f)
        for rule in data["rules"]:
            behavior = rule.get("behavior", {})
            verb = behavior.get("verb")
            if verb:
                # verb might contain {{ }} interpolation -- skip those
                if "{{" not in verb:
                    assert verb in VALID_VERBS, (
                        f"{pattern_path.name} rule '{rule.get('id', '?')}': invalid verb '{verb}'"
                    )
