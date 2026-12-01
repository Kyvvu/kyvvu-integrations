"""Installed hook timeouts and the budget reserved for emitting an answer."""

HOOK_TIMEOUTS = {
    "PreToolUse": 10,
    "PostToolUse": 10,
    "PostToolUseFailure": 10,
    "SessionStart": 30,
    "SessionEnd": 30,
    "SubagentStart": 10,
    "SubagentStop": 10,
}

# Reserve a fifth of the host timeout for interpreter startup and JSON output.
HOOK_WORK_FRACTION = 0.8
