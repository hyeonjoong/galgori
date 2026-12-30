"""UserPromptSubmit: adds one line of context."""

import json

print(json.dumps({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "Answer in short sentences."}}))
