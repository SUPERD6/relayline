"""Record gh pr list calls and apply their state and limit to the fixture."""
import json
import os
import sys
import time
from pathlib import Path

with Path(os.environ["FAKE_LOG"]).open("a", encoding="utf-8", newline="") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
if sys.argv[1:3] != ["pr", "list"]:
    sys.exit("unexpected gh command")
response = Path(os.environ["FAKE_GH_STATE"]).read_text(encoding="utf-8")
state = sys.argv[sys.argv.index("--state") + 1]
limit = int(sys.argv[sys.argv.index("--limit") + 1])
if response == "error" or os.environ.get("FAKE_GH_FAIL_STATE") == state:
    sys.exit("private authentication failure")
if response == "timeout":
    time.sleep(60)
if response.startswith("["):
    rows = json.loads(response)
    # FAKE_GH_RACE=N: PR N still looked open in the open call and had merged by the merged call.
    race = os.environ.get("FAKE_GH_RACE")
    if state == "open" and race:
        rows = [{**r, "state": "OPEN", "mergedAt": None} if str(r["number"]) == race else r for r in rows]
    rows = [r for r in rows if state == "all" or r["state"].lower() == state]
    response = json.dumps(rows[:limit])
print(response)
