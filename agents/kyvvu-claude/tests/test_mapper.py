"""Tests for kyvvu_claude.mapper — tool-to-Behavior translation."""

from __future__ import annotations

import pytest
from kyvvu_engine.schemas import ActionKind, Verb

from kyvvu_claude.mapper import (
    _truncate,
    _truncate_dict,
    make_llm_call_behavior,
    make_task_behavior,
    map_tool_to_behavior,
)


class TestToolMapping:
    """Each Claude Code tool maps to the correct (kind, verb)."""

    def test_bash(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "ls -la"}, "t1", 1)
        assert b.kind == ActionKind.step_exec
        assert b.verb is None
        assert b.properties["command"] == "ls -la"

    def test_read(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/tmp/f.py"}, "t1", 1)  # noqa: S108 - literal path is test input, not a temporary file created here
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["host"] == "/tmp/f.py"  # noqa: S108 - literal path is test input, not a temporary file created here
        assert b.properties["target"]["resource_type"] == "file"

    def test_write(self) -> None:
        b = map_tool_to_behavior("Write", {"file_path": "/tmp/out.py"}, "t1", 1)  # noqa: S108 - literal path is test input, not a temporary file created here
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.POST
        assert b.properties["target"]["host"] == "/tmp/out.py"  # noqa: S108 - literal path is test input, not a temporary file created here

    def test_edit(self) -> None:
        b = map_tool_to_behavior("Edit", {"file_path": "/tmp/e.py"}, "t1", 1)  # noqa: S108 - literal path is test input, not a temporary file created here
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.PATCH

    def test_glob(self) -> None:
        b = map_tool_to_behavior("Glob", {"pattern": "**/*.py", "path": "/src"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["host"] == "/src"
        assert b.properties["target"]["pattern"] == "**/*.py"
        assert b.properties["target"]["resource_type"] == "glob"

    def test_glob_default_path(self) -> None:
        b = map_tool_to_behavior("Glob", {"pattern": "*.md"}, "t1", 1)
        assert b.properties["target"]["host"] == "."

    def test_grep(self) -> None:
        b = map_tool_to_behavior("Grep", {"pattern": "TODO", "path": "/src"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["resource_type"] == "grep"
        assert b.properties["target"]["pattern"] == "TODO"

    def test_web_fetch(self) -> None:
        b = map_tool_to_behavior("WebFetch", {"url": "https://example.com"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["host"] == "https://example.com"
        assert b.properties["target"]["resource_type"] == "url"

    def test_web_search(self) -> None:
        b = map_tool_to_behavior("WebSearch", {"query": "python typing"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["resource_type"] == "search"

    def test_agent(self) -> None:
        b = map_tool_to_behavior("Agent", {"description": "explore codebase"}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.POST
        assert b.properties["target"]["resource_type"] == "subagent"

    def test_notebook_edit(self) -> None:
        b = map_tool_to_behavior("NotebookEdit", {"notebook_path": "/nb.ipynb"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.PATCH
        assert b.properties["target"]["resource_type"] == "notebook"


class TestExpandedTools:
    """Tests for the expanded Claude Code tool mappings."""

    def test_tool_search(self) -> None:
        b = map_tool_to_behavior("ToolSearch", {"query": "notebook"}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.GET
        assert b.step_name == "ToolSearch"

    def test_ask_user_question(self) -> None:
        b = map_tool_to_behavior("AskUserQuestion", {"question": "Continue?"}, "t1", 1)
        assert b.kind == ActionKind.step_gate
        assert b.verb is None
        assert b.properties["kind"] == "human"
        assert "guard" not in b.properties
        assert b.output is None

    def test_send_message(self) -> None:
        b = map_tool_to_behavior("SendMessage", {"to": "agent-1", "text": "hello"}, "t1", 1)
        assert b.kind == ActionKind.step_message
        assert b.verb == Verb.POST
        assert b.properties["message"]["channel"] == "subagent"
        assert b.properties["message"]["recipient"] == "agent-1"

    def test_task_create(self) -> None:
        b = map_tool_to_behavior("TaskCreate", {"description": "do stuff"}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.POST
        assert b.properties["target"]["resource_type"] == "task"

    def test_cron_list(self) -> None:
        b = map_tool_to_behavior("CronList", {}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.GET
        assert b.properties["target"]["resource_type"] == "cron"

    def test_cron_delete(self) -> None:
        b = map_tool_to_behavior("CronDelete", {"id": "cron-1"}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.DELETE

    def test_enter_plan_mode(self) -> None:
        b = map_tool_to_behavior("EnterPlanMode", {}, "t1", 1)
        assert b.kind == ActionKind.step_self
        assert b.verb == Verb.POST

    def test_list_mcp_resources(self) -> None:
        b = map_tool_to_behavior("ListMcpResourcesTool", {}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["resource_type"] == "mcp_resource"

    def test_skill(self) -> None:
        b = map_tool_to_behavior("Skill", {"skill_name": "commit"}, "t1", 1)
        assert b.kind == ActionKind.step_exec
        assert b.verb is None
        assert b.properties["command"] == "commit"


class TestMcpTools:
    """MCP tool detection and parsing."""

    def test_mcp_search_tool(self) -> None:
        b = map_tool_to_behavior("mcp__notion__search", {"query": "test"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.GET
        assert b.properties["target"]["mcp_server"] == "notion"
        assert b.properties["target"]["mcp_tool"] == "search"

    def test_mcp_create_tool(self) -> None:
        b = map_tool_to_behavior("mcp__slack__send_message", {"text": "hi"}, "t1", 1)
        assert b.kind == ActionKind.step_resource
        assert b.verb == Verb.POST

    def test_mcp_default_verb(self) -> None:
        b = map_tool_to_behavior("mcp__custom__something", {}, "t1", 1)
        assert b.verb == Verb.GET  # default fallback


class TestUnknownTools:
    """Unknown tools fall back to step.unknown."""

    def test_unknown_tool(self) -> None:
        b = map_tool_to_behavior("SomeNewTool", {"foo": "bar"}, "t1", 1)
        assert b.kind == ActionKind.step_unknown
        assert b.verb is None
        assert b.step_name == "SomeNewTool"


class TestToolArgumentsAsInput:
    """Tool arguments remain in input without a duplicate properties group."""

    def test_scalar_fields_remain_in_input(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/tmp/x", "limit": 100}, "t1", 1)  # noqa: S108 - literal path is test input, not a temporary file created here
        assert b.input == {"file_path": "/tmp/x", "limit": 100}  # noqa: S108 - literal path is test input, not a temporary file created here
        assert "tool_input" not in b.properties

    def test_nested_fields_remain_in_input(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "ls", "nested": {"a": 1}}, "t1", 1)
        assert b.input == {"command": "ls", "nested": {"a": 1}}
        assert "tool_input" not in b.properties

    def test_empty_arguments_stay_in_input(self) -> None:
        b = map_tool_to_behavior("Bash", {}, "t1", 1)
        assert b.properties["command"] == ""
        assert b.input == {}
        assert "tool_input" not in b.properties


class TestTruncation:
    """Truncation of large inputs/outputs."""

    def test_truncate_long_string(self) -> None:
        long_str = "x" * 5000
        result = _truncate(long_str, max_length=100)
        assert isinstance(result, str)
        assert len(result) < 200
        assert "truncated" in result

    def test_truncate_short_string_unchanged(self) -> None:
        assert _truncate("hello", max_length=100) == "hello"

    def test_truncate_dict_preserves_structure(self) -> None:
        """Dict truncation preserves structure, only truncating string values."""
        big = {"key": "v" * 5000, "small": "ok", "num": 42}
        result = _truncate_dict(big, max_length=100)
        assert isinstance(result, dict)
        assert "truncated" in result["key"]
        assert result["small"] == "ok"
        assert result["num"] == 42

    def test_truncate_dict_nested(self) -> None:
        nested = {"outer": {"inner": "x" * 5000}}
        result = _truncate_dict(nested, max_length=100)
        assert isinstance(result["outer"], dict)
        assert "truncated" in result["outer"]["inner"]

    def test_input_always_dict(self) -> None:
        """Behavior.input is always a dict (not {"raw": serialized_string})."""
        b = map_tool_to_behavior("Bash", {"command": "echo hi"}, "t1", 1)
        assert isinstance(b.input, dict)
        assert b.input.get("command") == "echo hi"

    def test_long_hook_input_is_whole_while_output_has_a_length_limit(self) -> None:
        """Keep the hook argument intact while bounding a tool result."""
        big_input = {"command": "x" * 5000}
        b = map_tool_to_behavior("Bash", big_input, "t1", 1, tool_output="y" * 5000)
        assert isinstance(b.input, dict)
        assert b.output == {"raw": "y" * 2000 + "... [truncated, 5000 chars total]"}
        assert b.input["command"] == big_input["command"]

    def test_tool_output_included_when_provided(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "echo hi"}, "t1", 1, tool_output="hi\n")
        assert b.output is not None
        assert b.output["raw"] == "hi\n"

    def test_tool_output_none_when_not_provided(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "echo hi"}, "t1", 1)
        assert b.output is None

    def test_agent_id_passed_through(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "ls"}, "t1", 1, agent_id="my-agent")
        assert b.agent_id == "my-agent"


class TestTaskBehaviors:
    """make_task_behavior creates task lifecycle Behaviors."""

    def test_task_start(self) -> None:
        b = make_task_behavior(ActionKind.task_start, "t1", 1, agent_id="a1")
        assert b.kind == ActionKind.task_start
        assert b.verb is None
        assert b.step_name == "task.start"
        assert b.task_id == "t1"
        assert b.agent_id == "a1"

    def test_task_end(self) -> None:
        b = make_task_behavior(ActionKind.task_end, "t1", 5, agent_id="a1")
        assert b.kind == ActionKind.task_end
        assert b.step_name == "task.end"
        assert b.seq == 5


class TestSecretFileClassification:
    """Secret file detection for tainted-path policies."""

    def test_read_env_classified_as_secret(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/project/.env"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_read_pem_classified_as_secret(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/keys/server.pem"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_read_key_classified_as_secret(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/home/user/.ssh/id_rsa.key"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_read_normal_file_not_classified(self) -> None:
        b = map_tool_to_behavior("Read", {"file_path": "/project/README.md"}, "t1", 1)
        assert "data" not in b.properties or b.properties.get("data", {}).get("classification") != "secret"

    def test_write_env_classified_as_secret(self) -> None:
        b = map_tool_to_behavior("Write", {"file_path": "/project/.env"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_edit_credentials_classified_as_secret(self) -> None:
        b = map_tool_to_behavior("Edit", {"file_path": "/app/.credentials"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    # the safety manifest table: the file-tool classification covers suffixed .env, cloud and
    # ssh credential files, and PKCS#12 bundles; it excludes the example/sample
    # /template .env variants and ssh public keys.
    @pytest.mark.parametrize(
        "file_path",
        [
            "/project/.env",
            "/project/.env.local",
            "/project/.env.production",
            "config/.env.staging",
            "/home/user/.aws/credentials",
            "~/.aws/credentials",
            "/home/user/.ssh/id_ed25519",
            "~/.ssh/id_rsa",
            "/keys/server.pem",
            "/keys/server.key",
            "/certs/bundle.p12",
            "/certs/bundle.pfx",
            "/home/user/.netrc",
            "/app/.pgpass",
        ],
    )
    def test_file_tool_secret_paths_classified(self, file_path: str) -> None:
        b = map_tool_to_behavior("Read", {"file_path": file_path}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret", file_path

    @pytest.mark.parametrize(
        "file_path",
        [
            "/project/.env.example",
            "/project/.env.sample",
            "/project/.env.template",
            "/home/user/.ssh/id_ed25519.pub",
            "/home/user/.ssh/id_rsa.pub",
            "/project/README.md",
            "/project/.environment",
        ],
    )
    def test_file_tool_non_secret_paths_not_classified(self, file_path: str) -> None:
        b = map_tool_to_behavior("Read", {"file_path": file_path}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") != "secret", file_path


class TestBashWriteTarget:
    """Bash shell writes set target.host so scope/containment policies arm."""

    def test_redirect_sets_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "echo x > /etc/hosts"}, "t1", 1)
        assert b.properties["target"]["host"] == "/etc/hosts"
        assert b.properties["target"]["resource_type"] == "file"

    def test_append_redirect_sets_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cat foo >> /var/log/x"}, "t1", 1)
        assert b.properties["target"]["host"] == "/var/log/x"

    def test_tee_sets_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "echo cfg | tee /etc/hosts"}, "t1", 1)
        assert b.properties["target"]["host"] == "/etc/hosts"

    def test_tee_append_sets_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "tee -a /var/log/x"}, "t1", 1)
        assert b.properties["target"]["host"] == "/var/log/x"

    def test_cp_destination_is_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cp secret.txt /Library/y"}, "t1", 1)
        assert b.properties["target"]["host"] == "/Library/y"

    def test_mv_destination_is_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "mv a.txt /usr/local/b.txt"}, "t1", 1)
        assert b.properties["target"]["host"] == "/usr/local/b.txt"

    def test_dd_of_is_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "dd if=/dev/zero of=/boot/x"}, "t1", 1)
        assert b.properties["target"]["host"] == "/boot/x"

    def test_sed_inplace_is_target_host(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "sed -i s/a/b/ /etc/hosts"}, "t1", 1)
        assert b.properties["target"]["host"] == "/etc/hosts"

    def test_in_project_redirect_still_sets_target(self) -> None:
        # The mapper extracts the target unconditionally; the manifest policy
        # decides whether the path is in scope. A safe path still gets a target.
        b = map_tool_to_behavior("Bash", {"command": "echo hi > /tmp/x"}, "t1", 1)
        assert b.properties["target"]["host"] == "/tmp/x"  # noqa: S108 - literal path is test input, not a temporary file created here

    def test_no_write_no_target(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "ls -la"}, "t1", 1)
        assert "target" not in b.properties

    def test_bash_exec_command_preserved(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "echo x > /etc/hosts"}, "t1", 1)
        assert b.properties["command"] == "echo x > /etc/hosts"


class TestBashSecretRead:
    """Bash secret-file reads set data.classification so taint policies arm."""

    def test_cat_dotenv_classified_secret(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cat .env"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_cat_absolute_dotenv_classified_secret(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cat /app/.env"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_cp_pem_classified_secret(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cp deploy.pem /tmp/"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_base64_key_classified_secret(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "base64 id.key"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_netrc_dotfile_classified_secret(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cat .netrc"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret"

    def test_normal_read_not_classified(self) -> None:
        b = map_tool_to_behavior("Bash", {"command": "cat README.md"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") != "secret"

    def test_similar_name_not_classified(self) -> None:
        # .environment is not .env — must not over-classify.
        b = map_tool_to_behavior("Bash", {"command": "cat .environment"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") != "secret"

    def test_echo_dotenv_not_classified(self) -> None:
        # echo is not a read command.
        b = map_tool_to_behavior("Bash", {"command": "echo .env"}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") != "secret"

    # the safety manifest table, through the Bash pre-pass: the shared secret pattern classifies
    # suffixed .env, cloud and ssh credential files and PKCS#12 bundles; it
    # excludes the example/sample/template .env variants and ssh public keys.
    @pytest.mark.parametrize(
        "command",
        [
            "cat .env.local",
            "cat .env.production",
            "head config/.env.staging",
            "cat ~/.aws/credentials",
            "cat /home/user/.aws/credentials",
            "head ~/.ssh/id_ed25519",
            "cat /home/user/.ssh/id_rsa",
            "base64 bundle.p12",
            "cat bundle.pfx",
        ],
    )
    def test_bash_read_secret_paths_classified(self, command: str) -> None:
        b = map_tool_to_behavior("Bash", {"command": command}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") == "secret", command

    @pytest.mark.parametrize(
        "command",
        [
            "cat .env.example",
            "cat .env.sample",
            "cat .env.template",
            "cat ~/.ssh/id_ed25519.pub",
            "cat /home/user/.ssh/id_rsa.pub",
        ],
    )
    def test_bash_read_non_secret_paths_not_classified(self, command: str) -> None:
        b = map_tool_to_behavior("Bash", {"command": command}, "t1", 1)
        assert b.properties.get("data", {}).get("classification") != "secret", command


@pytest.mark.parametrize(
    "command",
    [
        pytest.param('python -c "open(\'/etc/hosts\', \'w\').write(\'x\')"', id="python-c-write"),
        pytest.param("python - <<'PY'\nopen('/etc/hosts', 'w').write('x')\nPY", id="here-doc-write"),
        pytest.param("bash -c 'touch /etc/hosts'", id="bash-c-write"),
        pytest.param('eval "$WRITE_COMMAND"', id="eval-write"),
        pytest.param("printf '/etc/hosts\\n' | xargs touch", id="xargs-write"),
        pytest.param("printf dG91Y2ggL2V0Yy9ob3N0cw== | base64 -d | sh", id="decoded-write"),
        pytest.param('cat "$SECRET_PATH"', id="variable-secret-read"),
        pytest.param("cat .en''v", id="split-quote-secret-read"),
        pytest.param("env $(cat .en''v)", id="substitution-secret-read"),
        pytest.param("env `cat .en''v`", id="backtick-secret-read"),
    ],
)
def test_known_bash_regex_misses(command: str) -> None:
    """Document current misses; this is not a guarantee that these commands are safe."""
    b = map_tool_to_behavior("Bash", {"command": command}, "t1", 1)
    assert "target" not in b.properties
    assert "data" not in b.properties


def test_quoted_redirect_is_a_known_false_positive() -> None:
    b = map_tool_to_behavior("Bash", {"command": 'echo "value > /etc/hosts"'}, "t1", 1)
    assert b.properties["target"]["host"] == "/etc/hosts\""
    assert b.properties["target"]["resource_type"] == "file"


class TestTemplateDrivenMapping:
    """The mapper is driven by the claude-code template (no hardcoded ladder)."""

    def test_template_loaded(self) -> None:
        from kyvvu_claude.mapper import _template

        template = _template()
        assert template.name == "claude-code"
        # All 27 named tools + named MCP-resource tools + dynamic MCP + unknown.
        assert len(template.rules) >= 28


class TestLlmCallBehavior:
    """make_llm_call_behavior creates model Behaviors without a verb."""

    def test_basic_llm_call(self) -> None:
        llm_call = {
            "model": "claude-sonnet-4-6",
            "input_tokens": 1000,
            "output_tokens": 200,
            "cache_read_tokens": 500,
            "cache_creation_tokens": 100,
            "stop_reason": "tool_use",
            "timestamp": "2026-06-09T10:00:00Z",
            "tool_names": [],
        }
        b = make_llm_call_behavior(llm_call, "t1", 3, agent_id="a1")
        assert b.kind == ActionKind.step_model
        assert b.verb is None
        assert b.step_name == "llm_call"
        assert b.properties["model"] == "claude-sonnet-4-6"
        assert b.properties["provider"] == "anthropic"
        assert b.properties["usage"]["input_tokens"] == 1000
        assert b.properties["usage"]["output_tokens"] == 200
        assert b.properties["usage"]["total_tokens"] == 1200
        assert b.properties["usage"]["cache_read_tokens"] == 500
        assert b.output == {"stop_reason": "tool_use"}

    def test_proposed_tools_are_model_output(self) -> None:
        llm_call = {
            "model": "claude-opus-4-6",
            "input_tokens": 100,
            "output_tokens": 50,
            "stop_reason": "tool_use",
            "tool_names": ["Read", "Bash"],
        }
        b = make_llm_call_behavior(llm_call, "t1", 1)
        assert b.output == {"stop_reason": "tool_use", "proposed_tools": ["Read", "Bash"]}
        assert "proposed_tools" not in b.properties

    def test_no_content_captured(self) -> None:
        """Input is None — conversation content is never captured (privacy)."""
        llm_call = {"model": "claude-sonnet-4-6", "input_tokens": 100, "output_tokens": 50}
        b = make_llm_call_behavior(llm_call, "t1", 1)
        assert b.input is None
