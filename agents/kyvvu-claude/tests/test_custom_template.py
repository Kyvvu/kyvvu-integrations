"""A configured ``template_file`` replaces the built-in behaviour template.

Proves the two halves of the feature end to end, driven through the real
``handle_pre_tool_use`` hook:

- A replaced template changes the AAG, and a policy written against the new
  property fires: a custom template tags ``Bash`` commands starting with
  ``terraform`` as ``properties.resource_type: infrastructure``, and a manifest
  policy on that property denies the call.
- The Claude-side Python pre-pass still runs on top of whatever template is
  loaded: the same custom template renders the pre-pass's derived Bash write
  target, which only the pre-pass can produce.
"""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from kyvvu_claude import config as config_mod
from kyvvu_claude import mapper, policy_cache
from kyvvu_claude import session as session_mod
from kyvvu_claude.session_handlers import handle_pre_tool_use

# A template that tags terraform shell commands as infrastructure and, for other
# Bash writes, surfaces the pre-pass's derived write target. ``name_pattern`` is
# a case-insensitive regex against the context's name; the mapper sets no name,
# so the terraform rule matches on an exact command and the write rule proves the
# pre-pass populated ``write_target``.
_CUSTOM_TEMPLATE = """
name: custom-claude
version: "1.0"
rules:
  - id: terraform
    description: Terraform shell command is infrastructure
    match:
      tool_name: "Bash"
      command: "terraform apply"
    behavior:
      kind: "step.exec"
      step_name: "Bash"
      properties:
        command: "{{ command }}"
        resource_type: "infrastructure"

  - id: bash_write
    description: Shell command that writes a target (pre-pass derived)
    match:
      tool_name: "Bash"
      is_bash_write: true
    behavior:
      kind: "step.exec"
      step_name: "Bash"
      properties:
        command: "{{ command }}"
        write_target: "{{ write_target }}"

  - id: bash
    description: Any other shell command
    match:
      tool_name: "Bash"
    behavior:
      kind: "step.exec"
      step_name: "Bash"
      properties:
        command: "{{ command }}"
"""

# A manifest with one policy that denies any infrastructure command. The policy
# is compliant only when the resource type is NOT infrastructure, so a match
# violates (``not`` inverts the positive ``field_matches_regex`` assertion).
_MANIFEST_POLICY = {
    "id": 1,
    "name": "No infrastructure changes",
    "enforcement_point": "step_execution",
    "rule_type": "not",
    "params": {
        "condition": {
            "rule_type": "field_matches_regex",
            "params": {"field": "properties.resource_type", "pattern": "^infrastructure$"},
        }
    },
    "severity": "critical",
    "enabled": True,
}


@pytest.fixture()
def custom_template_dir(tmp_config_dir: Path) -> Path:
    """A config dir pointing at a custom template, with its policy cached."""
    template_path = tmp_config_dir / "custom.template.yaml"
    template_path.write_text(_CUSTOM_TEMPLATE, encoding="utf-8")
    config_mod.save(
        config_mod.Config(
            api_url="http://localhost:8000",
            api_key="KvKey-test-custom",
            agent_id="claude-code-custom",
            enforce=True,
            log_location="none",
            incident_location="none",
            environment="development",
            risk_classification="limited",
            template_file=str(template_path),
        ),
        config_dir=tmp_config_dir,
    )
    policy_cache.write([_MANIFEST_POLICY], tmp_config_dir)
    return tmp_config_dir


def _decision(result: dict[str, object]) -> str | None:
    output = result.get("hookSpecificOutput")
    if not isinstance(output, dict):
        return None
    decision = output.get("permissionDecision")
    return decision if isinstance(decision, str) else None


def test_replaced_template_changes_the_aag(custom_template_dir: Path) -> None:
    # The built-in template maps a terraform Bash call to a plain step.exec with
    # no resource_type; the custom template passed by path replaces it and tags
    # the same call as infrastructure. The caller resolves the path — the mapper
    # does not read the configuration.
    template_path = str(custom_template_dir / "custom.template.yaml")
    builtin = mapper.map_tool_to_behavior("Bash", {"command": "terraform apply"}, "t1", 1)
    assert "resource_type" not in builtin.properties

    custom = mapper.map_tool_to_behavior(
        "Bash", {"command": "terraform apply"}, "t1", 1, template_path=template_path
    )
    assert custom.properties["resource_type"] == "infrastructure"


def test_custom_template_policy_fires_through_the_hook(
    custom_template_dir: Path, monkeypatch: pytest.MonkeyPatch, bind_scripted_serve
) -> None:
    bind_scripted_serve()
    # The hooks never resolve the project root from the process's working
    # directory, so they run from anywhere; make that visible by parking the
    # process where nothing about the session lives.
    monkeypatch.chdir("/")
    session = "custom-terraform"
    session_mod.create_session(session, config_dir=custom_template_dir)
    with patch("kyvvu_claude.config.CONFIG_DIR", custom_template_dir):
        result = handle_pre_tool_use(
            {
                "hook_event_name": "PreToolUse",
                "session_id": session,
                "cwd": "/Users/dev/project",
                "tool_name": "Bash",
                "tool_input": {"command": "terraform apply"},
            },
            config_dir=custom_template_dir,
        )
    # The replaced template emitted properties.resource_type: infrastructure, and
    # the manifest policy on that property denied the call.
    assert _decision(result) == "deny"
    reason = str(result["hookSpecificOutput"]["permissionDecisionReason"])
    assert "No infrastructure changes" in reason


def test_pre_pass_still_runs_under_a_custom_template(custom_template_dir: Path) -> None:
    # The custom template renders {{ write_target }}, which only the Python
    # pre-pass can produce — proving it still runs on top of a replaced template.
    template_path = str(custom_template_dir / "custom.template.yaml")
    behavior = mapper.map_tool_to_behavior(
        "Bash", {"command": "echo hi > out.txt"}, "t1", 1, template_path=template_path
    )
    assert behavior.properties["write_target"] == "out.txt"


@pytest.mark.parametrize('format_version', [1, 2])
def test_overlay_preserves_rule_format_and_colliding_id(tmp_path, format_version):
    import yaml

    path = tmp_path / 'overlay.yaml'
    literal = {'$expr': 'missing_name'} if format_version == 1 else {'$expr': "raw['tool_input']['value']"}
    path.write_text(yaml.safe_dump({'format_version': format_version, 'rules': [{
        'id': 'llm_call', 'match': {'tool_name': 'MyModel'}, 'behavior': {
            'kind': 'step.model', 'properties': {'literal': literal, 'items': [literal]},
        },
    }]}))
    result = mapper.map_tool_to_behavior('MyModel', {'value': 7}, 't', 1, template_path=str(path))
    assert result.kind.value == 'step.model'
    assert result.properties['literal'] == (literal if format_version == 1 else 7)
    assert result.properties['items'] == ([literal] if format_version == 1 else [7])
    assert result.input == {'value': 7}


@pytest.mark.parametrize("format_version", [1, 2])
def test_replacement_omitting_bash_still_denies_unknown(tmp_path, monkeypatch, format_version):
    from fastapi.testclient import TestClient
    from kyvvu_engine import KyvvuRunner
    from kyvvu_claude import serve_events, serve_hooks, session_handlers

    template_path = tmp_path / "read-only.yaml"
    template_path.write_text(f"""format_version: {format_version}
rules:
  - id: read
    match: {{tool_name: Read}}
    behavior: {{kind: step.resource, verb: GET}}
""")
    monkeypatch.setenv("KYVVU_CLAUDE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(serve_hooks, "resident_client", None)
    monkeypatch.setattr(session_handlers, "resident_runner", None)
    config_mod.save(config_mod.Config(
        agent_id="agent", agent_key="agent", api_url="", enforce=True,
        template_file=str(template_path),
    ), tmp_path)
    app = KyvvuRunner.create_app(api_key="", api_url="", log_location="none", policies=[{
        "name": "Deny unknown", "rule_type": "not", "severity": "critical",
        "enforcement_point": "step_execution", "params": {"condition": {
            "rule_type": "current_is", "params": {"kind": "step.unknown"},
        }},
    }])
    serve_events.install(app)
    with TestClient(app) as client:
        event = {"session_id": "replacement", "hook_event_name": "SessionStart"}
        assert client.post("/hook", json=event).status_code == 200
        result = client.post("/hook", json={
            **event, "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "echo hello"}, "tool_use_id": "call-one",
        }).json()
    assert _decision(result) == "deny", result
    assert "Deny unknown" in str(result)
    behavior = mapper.map_tool_to_behavior("Bash", {"command": "echo hello"}, "t", 1,
                                            template_path=str(template_path))
    assert behavior.kind.value == "step.unknown"
