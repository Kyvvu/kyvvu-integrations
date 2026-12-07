"""Keep the documented event-and-tool-mapping table in step with the template.

The README's and the docs pages' "What Kyvvu sees" table lists one row per
behaviour-template rule: the rule id, the Claude Code tool it matches, and the
AAG action it emits. That table is written by hand, so it can fall behind the
template it describes. This test pins the rule ids and their match keys to the
same list the table enumerates and fails when the two drift, which forces the
documentation to be updated whenever a rule is added, removed or retargeted.

When this test fails, update the table in all three pages before re-pinning:

- ``kyvvu-claude/README.md`` ("What Kyvvu sees")
- ``docs/integrations/claude-code.md`` ("What Kyvvu sees")
- ``docs-site/content/integrations/claude-code.md`` ("What Kyvvu sees")
"""

from __future__ import annotations

import yaml

from kyvvu_claude.mapper import _TEMPLATE_PATH

# Every rule in ``claude-code.template.yaml``, pinned as
# ``(rule id, match selector, emitted kind, emitted verb)``. The match selector
# is the tool name the rule matches, ``is_mcp`` for the dynamic MCP rule, or
# ``*`` for the catch-all with an empty match. ``verb`` is the literal verb the
# rule emits, or ``""`` when the rule emits none (or a templated one). This is
# the same list the documented mapping table enumerates; the table and this
# tuple must be edited together.
DOCUMENTED_RULES: tuple[tuple[str, str, str, str], ...] = (
    ("native_gate", "native_gate", "step.gate", ""),
    ("input_denial", "input_denial", "step.unknown", ""),
    ("task_boundary", "task_boundary", "{{ kind }}", ""),
    ("llm_call", "llm_call", "step.model", ""),
    ("bash_write_secret", "Bash", "step.exec", ""),
    ("bash_write", "Bash", "step.exec", ""),
    ("bash_secret", "Bash", "step.exec", ""),
    ("bash", "Bash", "step.exec", ""),
    ("skill", "Skill", "step.exec", ""),
    ("read_secret", "Read", "step.resource", "GET"),
    ("read", "Read", "step.resource", "GET"),
    ("glob_secret", "Glob", "step.resource", "GET"),
    ("glob", "Glob", "step.resource", "GET"),
    ("grep_secret", "Grep", "step.resource", "GET"),
    ("grep", "Grep", "step.resource", "GET"),
    ("write_secret", "Write", "step.resource", "POST"),
    ("write", "Write", "step.resource", "POST"),
    ("edit_secret", "Edit", "step.resource", "PATCH"),
    ("edit", "Edit", "step.resource", "PATCH"),
    ("notebook_edit", "NotebookEdit", "step.resource", "PATCH"),
    ("web_fetch", "WebFetch", "step.resource", "GET"),
    ("web_search", "WebSearch", "step.resource", "GET"),
    ("agent", "Agent", "step.self", "POST"),
    ("send_message", "SendMessage", "step.message", "POST"),
    ("tool_search", "ToolSearch", "step.self", "GET"),
    ("ask_user_question", "AskUserQuestion", "step.gate", ""),
    ("task_create", "TaskCreate", "step.self", "POST"),
    ("task_get", "TaskGet", "step.self", "GET"),
    ("task_list", "TaskList", "step.self", "GET"),
    ("task_output", "TaskOutput", "step.self", "GET"),
    ("task_stop", "TaskStop", "step.self", "POST"),
    ("task_update", "TaskUpdate", "step.self", "PATCH"),
    ("enter_plan_mode", "EnterPlanMode", "step.self", "POST"),
    ("exit_plan_mode", "ExitPlanMode", "step.self", "POST"),
    ("enter_worktree", "EnterWorktree", "step.self", "POST"),
    ("exit_worktree", "ExitWorktree", "step.self", "POST"),
    ("cron_create", "CronCreate", "step.self", "POST"),
    ("cron_delete", "CronDelete", "step.self", "DELETE"),
    ("cron_list", "CronList", "step.self", "GET"),
    ("list_mcp_resources", "ListMcpResourcesTool", "step.resource", "GET"),
    ("read_mcp_resource", "ReadMcpResourceTool", "step.resource", "GET"),
    ("mcp_dynamic", "is_mcp", "step.resource", ""),
    ("unknown", "*", "step.unknown", ""),
)


def _rule_selector(match: dict) -> str:
    """Return the selector the documented table keys a rule on.

    The tool name for a literal rule, ``is_mcp`` for the dynamic MCP rule, or
    ``*`` for the catch-all with an empty match.
    """
    if not match:
        return "*"
    if match.get("is_mcp") is True:
        return "is_mcp"
    return str(match.get("tool_name", match.get("event", "")))


def _template_rules() -> tuple[tuple[str, str, str, str], ...]:
    """Read ``(id, selector, kind, verb)`` from the built-in template, in order."""
    loaded = yaml.safe_load(_TEMPLATE_PATH.read_text(encoding="utf-8"))
    rows: list[tuple[str, str, str, str]] = []
    for rule in loaded["rules"]:
        behavior = rule.get("behavior", {})
        verb = str(behavior.get("verb", ""))
        # A templated verb (``{{ mcp_verb }}``) is not a literal; the table
        # describes it as derived, so pin it as empty here too.
        if verb.startswith("{{"):
            verb = ""
        rows.append(
            (
                str(rule["id"]),
                _rule_selector(rule.get("match", {})),
                str(behavior.get("kind", "")),
                verb,
            )
        )
    return tuple(rows)


def test_template_rules_match_the_documented_table() -> None:
    """The template's rules, in order, equal the documented mapping table.

    A rule added, removed or retargeted in ``claude-code.template.yaml`` fails
    this test until :data:`DOCUMENTED_RULES` and the table in the three docs
    pages are brought back into step.
    """
    assert _template_rules() == DOCUMENTED_RULES


def test_documented_rule_ids_are_unique() -> None:
    """No rule id is listed twice in the documented table."""
    ids = [rule_id for rule_id, *_ in DOCUMENTED_RULES]
    assert len(ids) == len(set(ids))
