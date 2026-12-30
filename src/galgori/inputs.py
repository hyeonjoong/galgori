"""Events as Claude Code sends them, after the examples in the official reference, and the ways to bend them."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from galgori import spec
from galgori.settings import Hook, matches, split_matcher

KOREAN = "\ud55c\uae00 \ud30c\uc77c \uc774\ub984\uacfc \uc774\ubaa8\uc9c0 \U0001f600 'quote' \"double\" $HOME `x`"
LONG = 200_000
COMMON = {"session_id", "prompt_id", "transcript_path", "cwd", "scratchpad_dir", "permission_mode", "hook_event_name"}
TOOL_INPUT: dict[str, dict[str, Any]] = {
    "Bash": {"command": "echo hello", "description": "Say hello", "timeout": 120000, "run_in_background": False},
    "PowerShell": {"command": "Write-Output hello", "description": "Say hello"},
    "Monitor": {"command": "tail -f app.log", "description": "Watch the log"},
    "Write": {"file_path": "@notes.txt", "content": "hello\n"},
    "Edit": {"file_path": "@notes.txt", "old_string": "hello", "new_string": "hello there", "replace_all": False},
    "NotebookEdit": {"notebook_path": "@book.ipynb", "new_source": "print(1)"},
    "Read": {"file_path": "@notes.txt"},
    "Glob": {"pattern": "**/*.txt"},
    "Grep": {"pattern": "hello", "path": "@"},
    "WebFetch": {"url": "https://example.com/", "prompt": "Summarize the page"},
    "WebSearch": {"query": "hello"},
    "Agent": {"prompt": "Find the notes", "description": "Find notes", "subagent_type": "Explore"},
}
SPECIFIC: dict[str, dict[str, Any]] = {
    "SessionStart": {"source": "startup", "model": "claude-opus-5"},
    "Setup": {"trigger": "init"},
    "InstructionsLoaded": {"file_path": "@CLAUDE.md", "memory_type": "Project", "load_reason": "session_start"},
    "UserPromptSubmit": {"prompt": "Write a function that adds two numbers"},
    "UserPromptExpansion": {"expansion_type": "slash_command", "command_name": "example-skill", "command_args": "one two", "command_source": "projectSettings", "prompt": "/example-skill one two"},
    "PreSkillShellCommand": {"tool_name": "Bash", "tool_input": {"command": "echo hello"}, "tool_use_id": "toolu_01", "command_name": "example-skill", "command_source": "projectSettings", "invoked_by": "user"},
    "MessageDisplay": {"turn_id": "turn-1", "message_id": "message-1", "index": 0, "final": False, "delta": "Here is the plan:\n"},
    "PreToolUse": {"tool_use_id": "toolu_01"},
    "PermissionRequest": {"permission_suggestions": []},
    "PostToolUse": {"tool_use_id": "toolu_01", "duration_ms": 12},
    "PostToolUseFailure": {"tool_use_id": "toolu_01", "error": "Exit code 1\nsomething failed", "is_interrupt": False, "duration_ms": 12},
    "PostToolBatch": {"tool_calls": [{"tool_name": "Read", "tool_input": {"file_path": "@notes.txt"}, "tool_use_id": "toolu_01", "tool_response": "1\thello"}]},
    "PermissionDenied": {"tool_use_id": "toolu_01", "reason": "[Irreversible Local Destruction]"},
    "Notification": {"message": "Claude needs your permission", "notification_type": "permission_prompt"},
    "SubagentStart": {"agent_id": "agent-1", "agent_type": "Explore"},
    "SubagentStop": {"stop_hook_active": False, "agent_id": "agent-1", "agent_type": "Explore", "agent_transcript_path": "@agent.jsonl", "last_assistant_message": "Done.", "background_tasks": [], "session_crons": []},
    "TaskCreated": {"task_id": "1", "task_subject": "Add a test", "task_description": "Test the sum", "teammate_name": "implementer", "team_name": "team-1"},
    "TaskCompleted": {"task_id": "1", "task_subject": "Add a test", "task_description": "Test the sum", "teammate_name": "implementer", "team_name": "team-1"},
    "Stop": {"stop_hook_active": False, "last_assistant_message": "Done.", "background_tasks": [], "session_crons": []},
    "StopFailure": {"error": "rate_limit", "error_details": "429 Too Many Requests", "last_assistant_message": "API Error: Rate limit reached"},
    "Interrupt": {"source": "user", "reason": "stop", "via": "terminal"},
    "TeammateIdle": {"teammate_name": "researcher", "team_name": "team-1"},
    "ConfigChange": {"source": "project_settings", "file_path": "@.claude/settings.json"},
    "CwdChanged": {"old_cwd": "@", "new_cwd": "@"},
    "DirectoryAdded": {"directory": "@", "source": "slash_command"},
    "FileChanged": {"file_path": "@notes.txt", "event": "change"},
    "WorktreeCreate": {"name": "feature-one"},
    "WorktreeRemove": {"worktree_path": "@.claude/worktrees/feature-one"},
    "PreCompact": {"trigger": "manual", "custom_instructions": None},
    "PostCompact": {"trigger": "manual", "compact_summary": "Summary of the conversation"},
    "PreModelSwitch": {"from_model": "claude-sonnet-5", "to_model": "claude-opus-5", "requested_model": "opus", "source": "command"},
    "PostModelSwitch": {"from_model": "claude-sonnet-5", "to_model": "claude-opus-5", "requested_model": "opus", "source": "command"},
    "SessionEnd": {"reason": "other"},
    "Elicitation": {"mcp_server_name": "my-server", "message": "Your name?", "mode": "form", "requested_schema": {"type": "object", "properties": {"name": {"type": "string"}}}},
    "ElicitationResult": {"mcp_server_name": "my-server", "action": "accept", "content": {"name": "example"}, "mode": "form"},
}
RESPONSE: dict[str, dict[str, Any]] = {
    "Write": {"filePath": "@notes.txt", "type": "create"},
    "Edit": {"filePath": "@notes.txt", "oldString": "hello", "newString": "hello there"},
    "Read": {"type": "text", "file": {"filePath": "@notes.txt", "content": "hello\n", "numLines": 2, "startLine": 1, "totalLines": 2}},
}
WITH_EFFORT = {"PreToolUse", "PostToolUse", "Stop", "SubagentStop"}
NO_MODE = {"SessionStart", "Setup", "InstructionsLoaded", "MessageDisplay", "Notification", "SubagentStart", "TaskCreated", "StopFailure", "ConfigChange", "CwdChanged", "DirectoryAdded",
           "FileChanged", "WorktreeCreate", "WorktreeRemove", "PreCompact", "PostCompact", "PreModelSwitch", "PostModelSwitch", "SessionEnd", "Elicitation", "ElicitationResult"}


def place(value: Any, folder: str) -> Any:
    """Turn "@name" into a path in the temporary project."""
    if isinstance(value, dict):
        return {k: place(v, folder) for k, v in value.items()}
    if isinstance(value, list):
        return [place(v, folder) for v in value]
    if isinstance(value, str) and value.startswith("@"):
        return str(Path(folder) / value[1:])
    return value


def pick(hook: Hook) -> str | None:
    """A value that this hook's matcher accepts, or None if none was found."""
    event = hook.event
    known = spec.EVENTS[event].matcher
    if known == "none":
        return ""
    default = str(SPECIFIC[event].get(spec.MATCHED_FIELD[event], "")).removeprefix("@")
    names = split_matcher(event, hook.matcher) or []
    guess = re.sub(r"\.[*+]", "x", hook.matcher).strip("^$")
    values = (*TOOL_INPUT, *spec.TOOLS) if known == "tool" else (known or ())
    candidates = [default, *(n for n in names if n in values), *names, *values, guess, *guess.strip("()").split("|"), "mcp__memory__create_entities", "mcp__github__create_issue"]
    return next((c for c in candidates if c and matches(event, hook.matcher, c)), None)


def ordinary(hook: Hook, folder: str) -> dict[str, Any] | None:
    chosen = pick(hook)
    if chosen is None:
        return None
    event = hook.event
    body: dict[str, Any] = {
        "session_id": "galgori-test", "prompt_id": "550e8400-e29b-41d4-a716-446655440000", "transcript_path": "@transcript.jsonl", "cwd": "@", "scratchpad_dir": "@",
        "permission_mode": "default", "hook_event_name": event, **SPECIFIC[event],
    }
    if event in WITH_EFFORT:
        body["effort"] = {"level": "medium"}
    if event in NO_MODE:
        del body["permission_mode"]
    if event in spec.TOOL_EVENTS:
        body["tool_name"] = chosen
        body["tool_input"] = {**TOOL_INPUT.get(chosen, {"query": "hello"})}
        rule = re.fullmatch(r"\w+\((.*)\)", str(hook.handler.get("if", "")))
        if rule and "command" in body["tool_input"]:
            body["tool_input"]["command"] = rule[1].replace(":*", " status").replace("*", "status")
        if event == "PostToolUse":
            body["tool_response"] = RESPONSE.get(chosen, {"stdout": "hello\n", "stderr": "", "interrupted": False})
    elif chosen:
        body[spec.MATCHED_FIELD[event]] = "@" + chosen if event == "FileChanged" else chosen
    return place(body, folder)


TEXT_FIELDS = ("command", "content", "new_string", "prompt", "query", "pattern", "delta", "last_assistant_message", "message", "task_description", "compact_summary", "error_details", "command_args")


def with_text(body: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The same event with other text in its main field. None if the event carries no free text."""
    if isinstance(body.get("tool_input"), dict):
        inner = body["tool_input"]
        key = next((k for k in TEXT_FIELDS if k in inner), None)
        if key is None:
            return None
        return {**body, "tool_input": {**inner, key: f"echo {text}" if key == "command" else text}}
    key = next((k for k in TEXT_FIELDS if k in body), None)
    return {**body, key: text} if key else None


def bent(body: dict[str, Any]) -> dict[str, bytes]:
    """The unusual inputs, by name."""
    def raw(value: Any) -> bytes:
        return json.dumps(value, ensure_ascii=False).encode()

    found = {}
    for name, text in (("korean and emoji", KOREAN), ("very long text", "a" * LONG)):
        changed = with_text(body, text)
        if changed:
            found[name] = raw(changed)
    found["missing fields"] = raw({k: v for k, v in body.items() if k in COMMON})
    found["unknown fields"] = raw({**body, "galgori_new_field": {"nested": [1, None, True]}})
    whole = raw(body)
    found["input cut off"] = whole[: len(whole) // 2]
    found["empty input"] = b""
    return found
