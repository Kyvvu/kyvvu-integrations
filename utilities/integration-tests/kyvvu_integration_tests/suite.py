"""Import IntegrationTests as a base class in each integration's tests.

Set package, replay(case, template_path), config(**kwargs), and register(config).
A replay must drive the integration's capture entry point, returning actions.
"""
from __future__ import annotations

import ast
import copy
import importlib.util
import os
from pathlib import Path
import socket
from typing import Any, ClassVar
from unittest.mock import patch
import tomllib

import pytest
import yaml
from kyvvu_engine import PlatformClient
from kyvvu_engine.schemas import TASK_BOUNDARY_KINDS
from kyvvu_templates import BehaviorTemplate

from kyvvu_integration_tests.catalogue import load_catalogue, module_path, read_yaml, template_path
from kyvvu_integration_tests.coverage import render_coverage

SECTIONS = ["What it is", "Install", "Example", "What Kyvvu sees", "Version support", "Known limitations"]
LIMITATIONS = [
    "AAG action kinds and verbs never emitted", "Captured but ignored events and reasons",
    "Operations with no event", "Decisions that cannot be enforced and fallback behaviour",
]
BOUNDARY_VALUES = {kind.value for kind in TASK_BOUNDARY_KINDS}


def contains_fields(actual: dict[str, Any], expected: dict[str, Any]) -> bool:
    """Allow host envelope metadata while checking every promised template field."""
    for key, value in expected.items():
        if isinstance(value, dict):
            if not isinstance(actual.get(key), dict) or not contains_fields(actual[key], value):
                return False
        elif actual.get(key) != value:
            return False
    return True


class IntegrationTests:
    package: ClassVar[Path]

    @staticmethod
    def replay(case: dict[str, Any], path: Path) -> list[Any]:
        raise NotImplementedError("supply the integration's capture replay")

    @staticmethod
    def config(**kwargs: Any) -> Any:
        raise NotImplementedError("supply the integration's configuration factory")

    @staticmethod
    def register(config: Any) -> Any:
        raise NotImplementedError("supply the integration's registration entry point")

    def test_step_1_kind_and_layout(self) -> None:
        metadata = read_yaml(self.package / "integration.yaml")
        assert set(metadata) == {"name", "kind", "supported_versions", "certified"}
        assert metadata["kind"] in {"framework", "agent"}
        from kyvvu_integration_tests.status import check_folder
        check_folder(self.package, metadata["kind"])
        assert isinstance(metadata["certified"], bool)
        assert metadata["supported_versions"]
        module = module_path(self.package)
        for path in [
            "README.md", "CHANGELOG.md", "LICENSE", "pyproject.toml", "examples/offline.py",
            "docs/index.md", "skill/SKILL.md", "events/README.md", "events/catalogue.yaml",
            "events/ignored.yaml", "events/captured.yaml",
        ]:
            assert (self.package / path).is_file(), path
        for path in ("__init__.py", "mapper.py", "templates/__init__.py"):
            assert (module / path).is_file(), path
        assert list((self.package / "tests").glob("test_*.py"))
        assert list((module / "manifests").glob("*.yaml"))
        template_path(self.package)
        if metadata["kind"] == "agent":
            project = tomllib.loads((self.package / "pyproject.toml").read_text())["project"]
            assert project["name"] in project["scripts"]
            assert (module / "cli.py").is_file()

    def test_step_2_events_captured_or_explained(self) -> None:
        catalogue = load_catalogue(self.package)
        captured = {case["event"] for case in catalogue.cases}
        for event in catalogue.events:
            assert event["name"] in captured or event.get("not_capturable"), event["name"]

    def test_step_3_every_rule_maps_a_captured_event(self) -> None:
        template = BehaviorTemplate.from_path(template_path(self.package))
        catalogue = load_catalogue(self.package)
        for case in catalogue.cases:
            if not case.get("rule"):
                continue
            # Tag each rule to prove first-match-wins reaches this particular rule.
            tagged = copy.deepcopy(read_yaml(template_path(self.package)))
            for rule in tagged["rules"]:
                rule["behavior"]["step_name"] = rule["id"]
            selected = BehaviorTemplate(tagged).match(case["context"])
            assert selected is not None and selected["step_name"] == case["rule"], case["id"]
            assert template.match(case["context"]) == case["expected"], case["id"]

    def test_step_3_capture_uses_shared_template_functions(self, tmp_path: Path) -> None:
        catalogue = load_catalogue(self.package)
        original = BehaviorTemplate.match
        original_capture = BehaviorTemplate.capture
        for index, case in enumerate(catalogue.cases):
            if not case.get("rule"):
                continue
            contexts: list[dict[str, Any]] = []
            def spy(template: BehaviorTemplate, context: dict[str, Any]) -> Any:
                contexts.append(copy.deepcopy(context))
                return original(template, context)
            def capture_spy(template: BehaviorTemplate, context: dict[str, Any], **envelope: Any) -> Any:
                contexts.append(copy.deepcopy(context))
                return original_capture(template, context, **envelope)
            builtin = tmp_path / f"builtin-{index}.yaml"
            builtin.write_text(template_path(self.package).read_text())
            # from_path must be used by the integration, not just by this suite.
            with patch.object(BehaviorTemplate, "from_path", wraps=BehaviorTemplate.from_path) as loaded:
                with (patch.object(BehaviorTemplate, "match", spy),
                      patch.object(BehaviorTemplate, "capture", capture_spy)):
                    actions = self.replay(case, builtin)
            assert loaded.called, f"{case['id']}: integration bypasses BehaviorTemplate.from_path"
            assert any(all(context.get(k) == v for k, v in case["context"].items()) for context in contexts), case["id"]
            expected = case["expected"]
            assert any(
                action.kind.value == expected["kind"]
                and (action.verb.value if action.verb else None) == (expected.get("verb") or None)
                and (not expected.get("step_name") or action.step_name == expected["step_name"])
                and contains_fields(action.properties, expected.get("properties", {}))
                for action in actions
            ), case["id"]
            # A user replacement must change the action returned by the real mapper.
            data = read_yaml(template_path(self.package))
            marker = f"factory-{index}"
            replacement_kind = "step.unknown"
            if expected.get("verb"):
                replacement_kind = "step.resource" if expected["kind"] == "step.self" else "step.self"
            for rule in data["rules"]:
                if rule["id"] == case["rule"]:
                    rule["behavior"]["step_name"] = marker
                    properties = rule["behavior"].setdefault("properties", {})
                    if "$expr" in properties:
                        properties["$expr"] = f"dict(({properties['$expr']}), factory_contract={marker!r})"
                    else:
                        properties["factory_contract"] = marker
                    if expected["kind"] not in BOUNDARY_VALUES:
                        rule["behavior"]["kind"] = replacement_kind
            replacement = tmp_path / f"replacement-{index}.yaml"
            replacement.write_text(yaml.safe_dump(data, sort_keys=False))
            assert any(
                action.step_name == marker and action.properties.get("factory_contract") == marker
                and (expected["kind"] in BOUNDARY_VALUES or action.kind.value == replacement_kind)
                for action in self.replay(case, replacement)
            ), case["id"]

    def test_step_3_mapper_has_no_mapping_logic(self) -> None:
        module = module_path(self.package)
        paths = [module / "mapper.py", *sorted((module / "mapping").glob("*.py"))]
        violations = []
        for path in paths:
            for node in ast.walk(ast.parse(path.read_text())):
                if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                    if node.value.id == "ActionKind" and node.attr != "step_unknown":
                        violations.append(f"{path.name}:{node.lineno}: ActionKind.{node.attr}")
                if isinstance(node, ast.Constant) and node.value in ("secret", "untrusted", "external"):
                    violations.append(f"{path.name}:{node.lineno}: classification outside template")
        assert not violations, violations

    def test_step_6_example_runs_offline(self, monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
        def no_network(*args: Any, **kwargs: Any) -> Any:
            raise AssertionError("offline example attempted a network connection")
        # Deny IP sockets; local agent IPC remains available.
        original = socket.socket.connect
        def connect(sock: socket.socket, address: Any) -> Any:
            if sock.family in {socket.AF_INET, socket.AF_INET6}:
                return no_network(address)
            return original(sock, address)
        monkeypatch.setattr(socket.socket, "connect", connect)
        monkeypatch.setattr(socket, "create_connection", no_network)
        for key in list(os.environ):
            if key.startswith(("KV_", "OPENAI_", "ANTHROPIC_", "LANGSMITH_")):
                monkeypatch.delenv(key)
        spec = importlib.util.spec_from_file_location("factory_offline", self.package / "examples/offline.py")
        assert spec is not None and spec.loader is not None
        example = importlib.util.module_from_spec(spec)
        # Examples may configure optional host telemetry/storage in their process.
        # Keep those settings local when running examples inside pytest.
        with patch.dict(os.environ):
            spec.loader.exec_module(example)
            executed = example.run()
        assert len(executed) == 1, executed
        output = capsys.readouterr().out
        assert "ALLOWED:" in output and "BLOCKED:" in output

    def test_step_7_docs(self) -> None:
        page = (self.package / "docs/index.md").read_text()
        assert [line[3:] for line in page.splitlines() if line.startswith("## ")] == SECTIONS
        assert [line[4:] for line in page.splitlines() if line.startswith("### ")] == LIMITATIONS
        assert render_coverage(self.package) in page
        assert "TODO" not in page and "PLACEHOLDER" not in page
        for part in page.split("### ")[1:]:
            assert part.split("\n", 1)[1].strip(), part

    def test_step_5_credentials_and_registration(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        for key in list(os.environ):
            if key.startswith("KV_"):
                monkeypatch.delenv(key)
        monkeypatch.setenv("HOME", str(tmp_path))
        local, other = self.config(), self.config()
        assert not local.api_key
        assert local.api_url == "https://platform.kyvvu.com"
        assert local.agent_key and local.agent_key == other.agent_key
        assert self.config(agent_key="explicit-key").agent_key == "explicit-key"
        configured = self.config(api_key="factory-test-key")
        class RegistrationObserved(Exception):
            pass
        with patch.object(PlatformClient, "register_agent", side_effect=RegistrationObserved) as register:
            with pytest.raises(RegistrationObserved):
                self.register(configured)
        profile = register.call_args.args[0]
        assert profile.metadata["integration"]
        identity = read_yaml(self.package / "integration.yaml")["name"]
        expected = {"decorator": "decorator", "claude-code": "kyvvu-claude", "acs": "kyvvu-acs"}.get(identity, identity)
        assert profile.metadata["integration"] == expected
