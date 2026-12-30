"""Fault: never looks at stop_hook_active."""

import json

print(json.dumps({"decision": "block", "reason": "Keep going."}))
