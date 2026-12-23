"""Import IntegrationTests as a base class in each integration's tests.

Set package, replay(case, template_path), config(**kwargs), and register(config).
A replay must drive the integration's capture entry point, returning actions.
"""
from __future__ import annotations

import ast
import copy
import importlib.util
import os
import re
import shlex
import subprocess
from importlib.metadata import distribution
from pathlib import Path
import socket
from typing import Any, ClassVar
from unittest.mock import patch
import tomllib

import pytest
import yaml
from kyvvu_engine import PlatformClient, Verb
from kyvvu_engine.schemas import TASK_BOUNDARY_KINDS
from kyvvu_templates import BehaviorTemplate

from kyvvu_integration_tests.catalogue import load_catalogue, module_path, read_yaml, template_path
from kyvvu_integration_tests.coverage import render_coverage
from kyvvu_integration_tests.release import install_requirement

SECTIONS = ["What it is", "Install", "Example", "What Kyvvu sees", "Version support", "Known limitations"]
LIMITATIONS = [
    "AAG action kinds and verbs never emitted", "Captured but ignored events and reasons",
    "Operations with no event", "Decisions that cannot be enforced and fallback behavior",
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
        assert {"name", "kind", "supported_versions", "certified"} <= metadata.keys() <= {
            "name", "kind", "supported_versions", "certified", "framework", "harness", "recognition",
        }
        assert metadata["kind"] in {"framework", "harness"}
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
        if metadata["kind"] == "harness":
            project = tomllib.loads((self.package / "pyproject.toml").read_text())["project"]
            assert project["name"] in project["scripts"]
            assert (module / "cli.py").is_file()

    def test_skill_commands_and_metadata(self) -> None:
        text = (self.package / "skill/SKILL.md").read_text()
        assert text.startswith("---\n"), "skill requires YAML front matter"
        front = yaml.safe_load(text.split("---", 2)[1])
        metadata = read_yaml(self.package / "integration.yaml")
        for field in ("name", "kind", metadata["kind"], "recognition"):
            assert front[field] == metadata[field], field
        assert front["description"] and front["recognition"]
        assert not re.search(r"#\d+|github\.com/Kyvvu/(?:platform|issues)|Placeholder", text)
        project = tomllib.loads((self.package / "pyproject.toml").read_text())["project"]
        installed = distribution(project["name"])
        relative = self.package.relative_to(self.package.parents[1]).as_posix()
        commands = re.findall(r"^```sh\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
        assert commands, "skill must document executable commands"
        lines = [shlex.split(line) for block in commands for line in block.splitlines() if line.strip()]
        install = ["uv", "pip", "install", install_requirement(self.package, project["name"])]
        assert install in lines
        for command in lines:
            if command[:3] == ["uv", "pip", "install"]:
                assert command == install
            elif command[0] == "uv":
                assert command[:5] == ["uv", "run", "--no-sync", "--directory", relative]
                assert command[5:] in (["python", "examples/offline.py"], ["pytest", "tests/", "-q"])
                assert (self.package / command[6]).exists()
            else:
                entries = {entry.name: entry for entry in installed.entry_points if entry.group == "console_scripts"}
                assert command[0] in entries, command
                entries[command[0]].load()
                result = subprocess.run(  # noqa: S603 - installed console script, help only
                    [command[0], command[1], "--help"], capture_output=True, text=True, check=True,
                )
                help_text = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
                for flag in (arg for arg in command[2:] if arg.startswith("--")):
                    assert flag in help_text, flag
        # The skill names `kyvvu connect` for the platform (utilities/README.md); the
        # kyvvu-cli and secrets boundaries are rules for authors, kept in that README.
        assert "kyvvu connect" in text
        # For the coding agent that follows the skill.
        assert "Never put an API key in source code, prompts, traces or committed files" in " ".join(text.split())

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
                    if expected.get("verb"):
                        rule["behavior"]["verb"] = "DELETE"
            replacement = tmp_path / f"replacement-{index}.yaml"
            replacement.write_text(yaml.safe_dump(data, sort_keys=False))
            assert any(
                action.step_name == marker and action.properties.get("factory_contract") == marker
                and (expected["kind"] in BOUNDARY_VALUES or action.kind.value == replacement_kind)
                and (not expected.get("verb") or action.verb is Verb.DELETE)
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

    @pytest.mark.parametrize("source", ["example", "skill"])
    def test_step_6_example_runs_offline(
        self, monkeypatch: pytest.MonkeyPatch, capsys: Any, tmp_path: Path, source: str,
    ) -> None:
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
        path = self.package / "examples/offline.py"
        if source == "skill":
            text = (self.package / "skill/SKILL.md").read_text()
            snippets = re.findall(r"^```python\n(.*?)^```", text, re.MULTILINE | re.DOTALL)
            if read_yaml(self.package / "integration.yaml")["kind"] == "framework":
                assert len(snippets) == 1, "framework skill needs one runnable local example"
                path = tmp_path / "skill_example.py"
                path.write_text(snippets[0])
            else:
                assert not snippets, "agent skills use setup commands and the hook replay example"
        spec = importlib.util.spec_from_file_location("factory_offline", path)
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
        headings = [line[3:] for line in page.splitlines() if line.startswith("## ")]
        assert headings[:3] == SECTIONS[:3]
        assert headings[-3:] == SECTIONS[-3:]
        assert [heading for heading in headings if heading in SECTIONS] == SECTIONS
        limitations = page.split("## Known limitations\n", 1)[1]
        assert [line[4:] for line in limitations.splitlines() if line.startswith("### ")] == LIMITATIONS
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
