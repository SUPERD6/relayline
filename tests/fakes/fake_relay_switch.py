"""#1133 fake new lead: it only switches to a new branch (no file is touched), then ends normally. No model calls."""
import json
import subprocess
import sys

sys.stdin.buffer.read()
subprocess.run(["git", "switch", "-q", "-c", "child-branch-1133"], check=True)
print(json.dumps({"type": "turn.completed"}))
