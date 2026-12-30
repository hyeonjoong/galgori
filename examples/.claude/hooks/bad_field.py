"""Fault: the wrong word for the decision."""

import json

print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "block"}}))
