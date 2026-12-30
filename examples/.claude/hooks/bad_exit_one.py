"""Fault: means to block, but exit code 1 does not block."""

import sys

print("Commands are not allowed here.", file=sys.stderr)
sys.exit(1)
