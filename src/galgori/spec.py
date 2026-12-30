"""What the official hook reference says, as data.

Source: https://code.claude.com/docs/en/hooks.md and tools-reference.md, read on 2026-12-30.
"""

from __future__ import annotations

from dataclasses import dataclass

DOCS = "https://code.claude.com/docs/en/hooks.md"
DOCS_DATE = "2026-12-30"

TOOLS = (
    "Agent Artifact AskUserQuestion Bash CodeHost CronCreate CronDelete CronList Edit EndConversation EnterPlanMode EnterWorktree "
    "ExitPlanMode ExitWorktree Glob Grep ListAgents ListConnectors ListMcpResourcesTool ListPlugins ListSkills LSP McpEvents Monitor "
    "NotebookEdit PowerShell PushNotification Read ReadMcpResourceTool ReadNotifications RemoteTrigger REPL ReportFindings ScheduleWakeup "
    "SearchMcpRegistry SearchPlugins SearchSkills SendFeedback SendMessage SendUserFile ShareOnboardingGuide Skill SubagentHandback "
    "SuggestConnectors SuggestPluginInstall SuggestSkills TaskCreate TaskGet TaskList TaskOutput TaskStop TaskUpdate TodoWrite ToolSearch "
    "WaitForMcpServers WebFetch WebSearch Workflow Write"
).split()

TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure", "PermissionRequest", "PermissionDenied"}
IF_EVENTS = TOOL_EVENTS | {"PreSkillShellCommand"}
HANDLER_TYPES = {"command", "http", "mcp_tool", "prompt", "agent"}

COMPACT = ("manual", "auto")
FREE = None  # the matcher is compared with names only the user knows


@dataclass(frozen=True)
class Event:
    exit2: str  # what exit code 2 does
    can_block: bool = False
    matcher: tuple[str, ...] | str | None = "none"  # "none": not supported, "tool": tool name, FREE, or the fixed values
    decision: bool = False  # top-level decision: "block"
    specific: tuple[str, ...] = ()  # fields allowed in hookSpecificOutput
    timeout: float = 600


_BLOCK_CONTEXT = ("additionalContext",)
_PERMISSION = ("permissionDecision", "permissionDecisionReason", "updatedInput", "additionalContext")

EVENTS: dict[str, Event] = {
    "PreToolUse": Event("blocks the tool call", True, "tool", True, _PERMISSION),
    "PermissionRequest": Event("is not read as a decision", False, "tool", False, ("decision",)),
    "UserPromptSubmit": Event("blocks the prompt", True, "none", True, ("additionalContext", "sessionTitle", "suppressOriginalPrompt"), 30),
    "UserPromptExpansion": Event("blocks the expansion", True, FREE, True, _BLOCK_CONTEXT),
    "PreSkillShellCommand": Event("blocks the command", True, ("Bash", "PowerShell"), True, _PERMISSION),
    "Stop": Event("keeps Claude from stopping", True, "none", True, _BLOCK_CONTEXT),
    "SubagentStop": Event("keeps the subagent from stopping", True, FREE, True, _BLOCK_CONTEXT),
    "TeammateIdle": Event("keeps the teammate working", True, "none", True),
    "TaskCreated": Event("cancels the new task", True, "none", True),
    "TaskCompleted": Event("keeps the task open", True, "none", True),
    "ConfigChange": Event("blocks the reload", True, ("user_settings", "project_settings", "local_settings", "policy_settings", "skills"), True),
    "StopFailure": Event(
        "is ignored", False,
        ("rate_limit", "authentication_failed", "oauth_org_not_allowed", "account_on_hold", "billing_error", "invalid_request", "model_not_found",
         "server_error", "max_output_tokens", "cloud_credential_error", "unknown"),
    ),
    "Interrupt": Event("is ignored", False, ("user", "session", "system"), timeout=30),
    "PostToolUse": Event("only shows stderr to Claude, the tool already ran", False, "tool", True,
                         ("additionalContext", "classifierContext", "updatedToolOutput", "updatedMCPToolOutput")),
    "PostToolUseFailure": Event("only shows stderr to Claude, the tool already failed", False, "tool", True, _BLOCK_CONTEXT),
    "PostToolBatch": Event("stops the loop before the next model call", True, "none", True, _BLOCK_CONTEXT),
    "PermissionDenied": Event("is ignored", False, "tool", False, ("retry",)),
    "Notification": Event(
        "is ignored", False,
        ("permission_prompt", "idle_prompt", "auth_success", "auth_storage_failure", "elicitation_dialog", "elicitation_url_dialog",
         "elicitation_complete", "elicitation_response", "agent_needs_input", "agent_completed", "quota_auto_resume_fired",
         "quota_auto_resume_stale", "quota_auto_resume_disabled", "plugin_notification"),
    ),
    "SubagentStart": Event("only shows stderr to the user", False, FREE, False, _BLOCK_CONTEXT),
    "SessionStart": Event("only shows stderr to the user", False, ("startup", "resume", "clear", "compact", "fork"), False,
                          ("additionalContext", "initialUserMessage", "sessionTitle", "watchPaths", "reloadSkills")),
    "Setup": Event("is ignored", False, ("init", "maintenance")),
    "SessionEnd": Event("only shows stderr to the user", False, ("clear", "resume", "logout", "prompt_input_exit", "other"), timeout=1.5),
    "CwdChanged": Event("only shows stderr to the user", False, "none", False, ("watchPaths",)),
    "DirectoryAdded": Event("is ignored", False, ("slash_command", "register_repo_root")),
    "FileChanged": Event("only shows stderr to the user", False, FREE, False, ("watchPaths",)),
    "PreCompact": Event("blocks compaction", True, COMPACT, True),
    "PostCompact": Event("only shows stderr to the user", False, COMPACT),
    "PreModelSwitch": Event("blocks the model switch", True, FREE, True, ("permissionDecision", "permissionDecisionReason"), 30),
    "PostModelSwitch": Event("only shows stderr to the user", False, FREE, False, _BLOCK_CONTEXT, 30),
    "Elicitation": Event("declines the request", True, FREE, True, ("action", "content")),
    "ElicitationResult": Event("declines the response", True, FREE, True, ("action", "content")),
    "WorktreeCreate": Event("makes worktree creation fail, as any code but 0 does", True, "none", False, ("worktreePath",)),
    "WorktreeRemove": Event("makes worktree removal fail, as any code but 0 does", True, "none"),
    "InstructionsLoaded": Event("is ignored", False, ("session_start", "nested_traversal", "path_glob_match", "include", "compact")),
    "MessageDisplay": Event("is ignored, the original text is shown", False, "none", False, ("displayContent",), 10),
}

# The field of the event that the matcher is compared with.
MATCHED_FIELD = {
    "SessionStart": "source", "Setup": "trigger", "SessionEnd": "reason", "Notification": "notification_type", "SubagentStart": "agent_type",
    "SubagentStop": "agent_type", "PreCompact": "trigger", "PostCompact": "trigger", "PreModelSwitch": "to_model", "PostModelSwitch": "to_model",
    "ConfigChange": "source", "DirectoryAdded": "source", "FileChanged": "file_path", "StopFailure": "error", "Interrupt": "source",
    "InstructionsLoaded": "load_reason", "UserPromptExpansion": "command_name", "PreSkillShellCommand": "tool_name",
    "Elicitation": "mcp_server_name", "ElicitationResult": "mcp_server_name", **dict.fromkeys(TOOL_EVENTS, "tool_name"),
}

# Exit code 2 and decision "block" cannot stop these, but Claude reads the reason.
TELLS_CLAUDE = ("PostToolUse", "PostToolUseFailure")
# On these events the reference says that "continue" is discarded.
CONTINUE_IGNORED = set("StopFailure Interrupt Setup InstructionsLoaded SessionEnd MessageDisplay Notification ConfigChange CwdChanged DirectoryAdded FileChanged "
                       "WorktreeRemove PreCompact PostCompact Elicitation ElicitationResult TaskCreated".split())
# On these events "onFailure": "block" has no effect.
ON_FAILURE_IGNORED = ("Stop", "SubagentStop", "TaskCompleted", "TeammateIdle")

UNIVERSAL = {"continue": bool, "stopReason": str, "suppressOutput": bool, "systemMessage": str, "terminalSequence": str}
OUTPUT_FIELDS = {*UNIVERSAL, "decision", "reason", "hookSpecificOutput"}
VALUES = {
    ("PreToolUse", "permissionDecision"): ("allow", "deny", "ask", "defer"),
    ("PreSkillShellCommand", "permissionDecision"): ("allow", "deny", "ask", "defer"),
    ("PreModelSwitch", "permissionDecision"): ("allow", "deny", "ask"),
    ("Elicitation", "action"): ("accept", "decline", "cancel"),
    ("ElicitationResult", "action"): ("accept", "decline", "cancel"),
}
CONTEXT_LIMIT = 10_000
STOP_CAP = 8
