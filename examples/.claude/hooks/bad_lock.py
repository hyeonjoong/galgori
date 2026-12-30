"""Fault: gives up when another copy is running."""

import os
import sys
import tempfile
import time

folder = os.path.join(tempfile.gettempdir(), "galgori-example-lock")
try:
    os.mkdir(folder)
except FileExistsError:
    print("Another copy is running.", file=sys.stderr)
    sys.exit(2)
try:
    time.sleep(0.6)
finally:
    os.rmdir(folder)
