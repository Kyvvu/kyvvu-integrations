"""A tool's verb is derived from its name or its SQL, by lists every integration shares."""

from __future__ import annotations

import pytest
from kyvvu_engine import Verb

from kyvvu_templates import BehaviorTemplate, derive_mcp_verb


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


@pytest.mark.parametrize(
    ("name", "verb"),
    [
        ("delete_customer", "DELETE"),
        ("update_customer", "PATCH"),
        ("send_email", "POST"),
        ("lookup_customer", "GET"),
        ("getCustomer", "GET"),
        # A write word outranks a read word.
        ("get_and_delete_user", "DELETE"),
        # Two actions, of which one is not known.
        ("search_and_refund", "POST"),
        ("find_or_book", "POST"),
        ("search_then_charge", "POST"),
        # A read word that does not start the name says nothing about the action.
        ("grant_read_access", "POST"),
        ("revoke_read_access", "POST"),
        ("mark_as_read", "POST"),
        ("clear_list", "POST"),
        ("drop_search_index", "POST"),
        ("cancel_search", "POST"),
        ("unsubscribe_mailing_list", "POST"),
        ("tavily_search", "POST"),
        ("github_search_repos", "POST"),
        ("sql_db_list_tables", "POST"),
        # A name that does not say is a write.
        ("python_repl", "POST"),
        ("terminal", "POST"),
        ("sql_db_query", "POST"),
        ("refund_customer", "POST"),
        (None, "POST"),
    ],
)
def test_tool_verb_expression(name: str | None, verb: str) -> None:
    """``tool_verb(name)`` never turns an unknown name into a read."""
    template = BehaviorTemplate({"format_version": 2, "rules": [{
        "id": "tool", "match": {"event": "on_tool_start"},
        "behavior": {"kind": "step.resource", "verb": {"$expr": "tool_verb(name or '')"}},
    }]})
    behavior = template.match({"event": "on_tool_start", "name": name})
    assert behavior is not None
    assert behavior["verb"] == verb


@pytest.mark.parametrize(
    ("arguments", "verb"),
    [
        ({"query": "SELECT * FROM customers"}, "GET"),
        ({"query": "WITH x AS (SELECT 1) SELECT * FROM x"}, "GET"),
        ({"query": "SELECT updated_at, deleted FROM customers"}, "GET"),
        ({"query": "DROP TABLE customers"}, "DELETE"),
        ({"query": "SELECT 1;\nDROP TABLE customers"}, "DELETE"),
        ({"query": "SELECT 1;\x0cDROP TABLE customers"}, "DELETE"),
        ({"query": "UPDATE customers SET name = 'x'"}, "PATCH"),
        ({"query": "INSERT INTO customers VALUES (1)"}, "POST"),
        ({"query": "VACUUM"}, "POST"),
        ({"query": "SELECT 1;"}, "GET"),
        # MySQL runs the text of such a comment.
        ({"query": "SELECT 1; /*!50000DROP TABLE customers*/"}, "DELETE"),
        # A second statement can start with a word that is not known.
        ({"query": "SELECT 1; RENAME TABLE a TO b"}, "POST"),
        ({"query": "SELECT 1; ANALYZE customers"}, "POST"),
        # A SELECT in a comment or in another argument does not hide a known statement.
        ({"query": "KILL 5 /* select */"}, "POST"),
        ({"query": "RENAME TABLE a TO b", "note": "select"}, "POST"),
        # The function replace() only reads, but the word counts, to be safe.
        ({"query": "SELECT replace(a, 'x', 'y') FROM t"}, "POST"),
        ({}, "POST"),
        # A write word in a string counts, to be safe.
        ({"query": "SELECT * FROM log WHERE action = 'delete'"}, "DELETE"),
        # An argument that the tool does not have cannot hide the statement.
        ({"sql": "DROP TABLE customers", "query": "SELECT 1"}, "DELETE"),
    ],
)
def test_sql_verb_expression(arguments: dict[str, str], verb: str) -> None:
    """``sql_verb(text)`` reads the text of a tool's arguments, as LangChain passes it."""
    template = BehaviorTemplate({"format_version": 2, "rules": [{
        "id": "sql", "match": {}, "behavior": {"kind": "step.resource", "verb": {"$expr": "sql_verb(input)"}},
    }]})
    behavior = template.match({"input": str(arguments)})
    assert behavior is not None
    assert behavior["verb"] == verb
