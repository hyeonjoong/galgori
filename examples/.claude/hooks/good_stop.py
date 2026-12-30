"""Stop: asks once for the tests, then lets Claude stop."""

import json
import sys

try:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
except ValueError:
    event = {}
if event and not event.get("stop_hook_active"):
    print(json.dumps({"decision": "block", "reason": "Run the tests before you stop."}))
