"""The installed CrewAI integration exposes its template to discovery clients."""
from __future__ import annotations

from importlib import resources
from importlib.metadata import distribution

from kyvvu.templates import available, load, read_source


def test_installed_crewai_template_is_advertised_and_usable() -> None:
    declared = {
        entry.name
        for entry in distribution("kyvvu-crewai").entry_points
        if entry.group == "kyvvu.templates"
    }
    assert "crewai" in declared

    expected = (resources.files("kyvvu_crewai.templates") / "crewai.template.yaml").read_text(encoding="utf-8")
    assert "crewai" in available()
    assert read_source("crewai") == expected
    template = load("crewai")
    assert template.name == "crewai"
    assert template.match({"event": "crew_kickoff_started", "name": "run"}) == {
        "kind": "task.start",
        "step_name": "run",
        "properties": {},
    }
