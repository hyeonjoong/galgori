"""Fault: fails on anything but plain English letters."""

import json
import sys

json.loads(sys.stdin.buffer.read().decode("ascii"))
