"""Framework adapters load their default YAML from the package they name."""

from __future__ import annotations

from pathlib import Path

import pytest
from kyvvu_templates import BehaviorTemplate

from kyvvu import Kyvvu

from tests.template_helpers import covering_yaml


def _template_yaml(name: str) -> str:
    return covering_yaml(name) + (
        "  - id: model\n"
        "    match: {kind: step.model}\n"
        f"    behavior: {{kind: step.model, step_name: {name}}}\n"
    )


def test_adapter_template_package_and_overrides_choose_the_right_template(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Package data supplies the default; env and explicit templates take precedence."""
    # Exercise lookup separately from the package-root export assertion.
    try:
        from kyvvu import FrameworkAdapter
    except ImportError:
        from kyvvu.integrations._base import FrameworkAdapter

    package = tmp_path / "thirdparty_templates"
    package.mkdir()
    (package / "__init__.py").write_text("", encoding="utf-8")
    (package / "foreign.template.yaml").write_text(
        _template_yaml("packaged"), encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delenv("KV_TEMPLATE_LOCATION", raising=False)

    class ForeignAdapter(FrameworkAdapter):
        template_name = "foreign"
        template_package = "thirdparty_templates"

    kv = Kyvvu(api_key="k", agent_id="agent-1")
    packaged = ForeignAdapter(kv)
    assert packaged.match({"kind": "step.model"})["step_name"] == "packaged"

    override = tmp_path / "override.yaml"
    override.write_text(_template_yaml("environment"), encoding="utf-8")
    monkeypatch.setenv("KV_TEMPLATE_LOCATION", str(override))
    configured = ForeignAdapter(Kyvvu(api_key="k", agent_id="agent-1"))
    assert configured.match({"kind": "step.model"})["step_name"] == "environment"

    explicit_path = tmp_path / "explicit.yaml"
    explicit_path.write_text(_template_yaml("explicit"), encoding="utf-8")
    explicit = ForeignAdapter(kv, template=BehaviorTemplate.from_path(explicit_path))
    assert explicit.match({"kind": "step.model"})["step_name"] == "explicit"
