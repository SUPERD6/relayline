"""An offline stand-in. It cannot run user-supplied text or interpret an approval as a future rule."""
import sys
from pathlib import Path

print("fixture check", flush=True)
if sys.stdin.readline() != "once\n":
    sys.exit(3)
with Path("checked").open("x", encoding="ascii") as marker:
    marker.write("one operation\n")
