"""Fault: a log line in front of the JSON, so the decision is lost."""

import json

print("checking the command")
print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "Not allowed."}}))
