"""kyvvu_templates is the public home of the behaviour-template system.

Its interface is exactly ``kyvvu_templates.__all__``: load a template and match
an event to behaviour fields, merge overrides onto them, derive an MCP tool's
verb from its name, find the templates
installed distributions declare, and the error a malformed template raises.
The kinds, verbs and configuration error it checks against are the engine's.
"""

from __future__ import annotations

import copy
import importlib
import importlib.util
import inspect
import re
import textwrap
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
from kyvvu_engine import ActionKind, KyvvuConfigError, Verb

PUBLIC_NAMES = {
    "BehaviorTemplate",
    "TemplateError",
    "deep_merge",
    "derive_mcp_verb",
    "discover_templates",
    "load_template",
}

SEARCH_TEMPLATE = """\
name: search-tools
version: "2"
rules:
  - id: web-search
    match: {event: on_tool_start, name_pattern: "^search"}
    behavior:
      kind: step.resource
      verb: GET
      step_name: "{{ name }}"
      properties:
        target: {host: "{{ kwargs.host | default('unknown') }}"}
  - id: any-tool
    match: {event: on_tool_start}
    behavior: {kind: step.unknown}
"""


def _templates() -> ModuleType:
    assert importlib.util.find_spec("kyvvu_templates") is not None, (
        "the kyvvu-templates distribution must provide an importable kyvvu_templates package"
    )
    return importlib.import_module("kyvvu_templates")


def _write(directory: Path, name: str, source: str) -> Path:
    path = directory / f"{name}.template.yaml"
    path.write_text(source, encoding="utf-8")
    return path


def _install_template_provider(
    root: Path, monkeypatch: pytest.MonkeyPatch, distribution_name: str, template_name: str,
) -> Path:
    """Make an installed distribution declare one template through its entry point."""
    package_name = f"template_provider_{uuid4().hex}"
    package = root / "src" / package_name
    package.mkdir(parents=True)
    template = _write(package, template_name, SEARCH_TEMPLATE)
    (package / "__init__.py").write_text(
        f"from pathlib import Path\ntemplate = Path(__file__).with_name({template.name!r})\n", encoding="utf-8",
    )
    dist_info = root / "site-packages" / f"{distribution_name.replace('-', '_')}-1.0.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: {distribution_name}\nVersion: 1.0\n", encoding="utf-8",
    )
    (dist_info / "entry_points.txt").write_text(
        f"[kyvvu.templates]\n{template_name} = {package_name}:template\n", encoding="utf-8",
    )
    monkeypatch.syspath_prepend(str(package.parent))
    monkeypatch.syspath_prepend(str(dist_info.parent))
    return template


def test_public_interface_is_exactly_the_template_names() -> None:
    templates = _templates()
    assert len(templates.__all__) == len(set(templates.__all__)), "__all__ must not contain duplicates"
    assert set(templates.__all__) == PUBLIC_NAMES
    for name in templates.__all__:
        symbol = getattr(templates, name)
        assert inspect.isclass(symbol) or inspect.isfunction(symbol), (
            f"kyvvu_templates.{name} must be a class or a function"
        )
        assert isinstance(symbol.__doc__, str) and symbol.__doc__.strip(), (
            f"kyvvu_templates.{name} is public and needs its own docstring"
        )


def test_a_loaded_template_turns_an_event_into_interpolated_behavior_fields(tmp_path: Path) -> None:
    templates = _templates()
    template = templates.load_template(_write(tmp_path, "search", SEARCH_TEMPLATE))

    assert isinstance(template, templates.BehaviorTemplate)
    assert (template.name, template.version) == ("search-tools", "2")
    search = {"event": "on_tool_start", "name": "search_web", "kwargs": {"host": "docs.kyvvu.com"}}
    assert template.match(search) == {
        "kind": "step.resource",
        "verb": "GET",
        "step_name": "search_web",
        "properties": {"target": {"host": "docs.kyvvu.com"}},
    }
    assert template.match({"event": "on_tool_start", "name": "search_news"})["properties"] == {
        "target": {"host": "unknown"},
    }
    # First match wins: the catch-all rule applies only to what the first rule leaves.
    assert template.match({"event": "on_tool_start", "name": "send_email"}) == {"kind": "step.unknown"}
    assert template.match({"event": "on_llm_start", "name": "search_web"}) is None


def test_template_error_is_the_engines_configuration_error(tmp_path: Path) -> None:
    templates = _templates()
    assert issubclass(templates.TemplateError, KyvvuConfigError)
    assert issubclass(templates.TemplateError, ValueError)

    legacy = textwrap.dedent(
        """\
        name: legacy
        rules:
          - id: llm-call
            conditions: {event: on_llm_start}
            behavior: {kind: step.model}
        """
    )
    names_rule_and_fix = re.escape("rule 'llm-call'") + ".*" + re.escape("'conditions' -> 'match'")
    with pytest.raises(KyvvuConfigError, match=names_rule_and_fix):
        templates.load_template(_write(tmp_path, "legacy", legacy))


@pytest.mark.parametrize(
    ("kind", "verb", "refused"),
    [("step.teleport", "GET", "step.teleport"), ("step.resource", "FETCH", "FETCH")],
    ids=["kind", "verb"],
)
def test_a_literal_kind_or_verb_outside_the_engine_vocabulary_is_refused_at_load(
    tmp_path: Path, kind: str, verb: str, refused: str,
) -> None:
    templates = _templates()
    misspelled = textwrap.dedent(
        f"""\
        name: misspelled
        rules:
          - id: bad-step
            match: {{event: on_tool_start}}
            behavior: {{kind: {kind}, verb: {verb}}}
        """
    )
    names_rule_and_value = re.escape("rule 'bad-step'") + ".*" + re.escape(repr(refused))
    with pytest.raises(templates.TemplateError, match=names_rule_and_value):
        templates.load_template(_write(tmp_path, "misspelled", misspelled))


def test_every_engine_action_kind_and_verb_loads_as_a_literal(tmp_path: Path) -> None:
    templates = _templates()
    kind_rules = [
        f"  - id: kind-{index}\n    match: {{kind: {kind.value}}}\n    behavior: {{kind: {kind.value}}}\n"
        for index, kind in enumerate(ActionKind)
    ]
    verb_rules = [
        f"  - id: verb-{index}\n    match: {{verb: {verb.value}}}\n"
        f"    behavior: {{kind: step.resource, verb: {verb.value}}}\n"
        for index, verb in enumerate(Verb)
    ]
    source = "name: vocabulary\nrules:\n" + "".join(kind_rules + verb_rules)
    template = templates.load_template(_write(tmp_path, "vocabulary", source))

    for kind in ActionKind:
        assert template.match({"kind": kind.value}) == {"kind": kind.value}
    for verb in Verb:
        assert template.match({"verb": verb.value}) == {"kind": "step.resource", "verb": verb.value}


def test_deep_merge_overlays_leaves_keeps_siblings_and_mutates_neither_input() -> None:
    templates = _templates()
    base = {
        "kind": "step.resource",
        "properties": {"target": {"host": "a.example", "trust": "internal"}, "tags": ["x"]},
    }
    overlay = {"properties": {"target": {"host": "b.example"}, "tags": ["y"]}, "step_name": "fetch"}
    before = copy.deepcopy((base, overlay))

    assert templates.deep_merge(base, overlay) == {
        "kind": "step.resource",
        "step_name": "fetch",
        "properties": {"target": {"host": "b.example", "trust": "internal"}, "tags": ["y"]},
    }
    assert (base, overlay) == before


def test_discover_templates_finds_each_template_with_its_declaring_distribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    templates = _templates()
    name = f"search-{uuid4().hex[:8]}"
    declared = _install_template_provider(tmp_path, monkeypatch, "sample-search-provider", name)

    entry = templates.discover_templates()[name]

    assert entry.dist is not None and entry.dist.name == "sample-search-provider"
    resource = entry.load()
    assert Path(str(resource)) == declared
    search = {"event": "on_tool_start", "name": "search_web"}
    assert templates.load_template(resource).match(search)["kind"] == "step.resource"


def test_discover_templates_refuses_a_name_two_distributions_declare(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    templates = _templates()
    name = f"search-{uuid4().hex[:8]}"
    _install_template_provider(tmp_path / "first", monkeypatch, "first-search-provider", name)
    _install_template_provider(tmp_path / "second", monkeypatch, "second-search-provider", name)

    with pytest.raises(ValueError, match=re.escape(name)) as refused:
        templates.discover_templates()
    named = set(re.findall(r"'([\w.-]+-provider)'", str(refused.value)))
    assert {"first-search-provider", "second-search-provider"} <= named
