"""PreToolUse: stops "git push" with exit code 2."""

import json
import sys

try:
    event = json.loads(sys.stdin.buffer.read().decode("utf-8"))
    command = event.get("tool_input", {}).get("command", "")
except (ValueError, AttributeError):
    print("The hook input could not be read.", file=sys.stderr)
    raise SystemExit(2) from None
if "git push" in command:
    print("Do not push. The person reviews and pushes.", file=sys.stderr)
    raise SystemExit(2)
