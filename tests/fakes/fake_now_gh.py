"""One recorded gh pr list call. No network, accounts or real Git repository."""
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
if response == "error":
    sys.exit("private authentication failure")
if response == "timeout":
    time.sleep(60)
print(response)
