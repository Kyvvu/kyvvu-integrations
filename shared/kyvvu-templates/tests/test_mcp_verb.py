"""An MCP tool's verb is derived from its name, by one list every integration shares."""

from __future__ import annotations

import pytest
from kyvvu_engine import Verb

from kyvvu_templates import derive_mcp_verb


@pytest.mark.parametrize(
    ("name", "verb"),
    [
        # The decision's acceptance names, as Claude Code spells them.
        ("mcp__github__add_comment", Verb.POST),
        ("mcp__github__push_files", Verb.POST),
        ("mcp__slack__post_message", Verb.POST),
        ("mcp__x__send_email", Verb.POST),
        # A bare tool name, and the prefix after a namespace separator.
        ("add_comment", Verb.POST),
        ("github_add_comment", Verb.POST),
        ("notion.create-page", Verb.POST),
        ("drive/upload_file", Verb.POST),
        # Case-insensitive, including camelCase names.
        ("ADD_COMMENT", Verb.POST),
        ("sendEmail", Verb.POST),
        ("deleteItem", Verb.DELETE),
        # Each write word maps to the engine verb for what it does.
        ("mcp__github__update_issue", Verb.PATCH),
        ("mcp__kv__set_value", Verb.PATCH),
        ("mcp__fs__move_file", Verb.PATCH),
        ("mcp__github__delete_file", Verb.DELETE),
        ("mcp__github__remove_label", Verb.DELETE),
        ("mcp__ci__trigger_workflow", Verb.POST),
        ("mcp__github__merge_pull_request", Verb.POST),
        # Reads, and names with no write word, are GET.
        ("mcp__weather__get_forecast", Verb.GET),
        ("mcp__notion__search", Verb.GET),
        ("mcp__Notion__notion-fetch", Verb.GET),
        ("mcp__github__list_settings", Verb.GET),
        ("mcp__custom__something", Verb.GET),
        ("", Verb.GET),
    ],
)
def test_derive_mcp_verb(name: str, verb: Verb) -> None:
    """A write word at the start of the name or after a separator makes it a write."""
    assert derive_mcp_verb(name) is verb
