"""Test-only entry point of the MCP server for what the answer to `ccx_run` says, not how fast. After 4 s ccx answers with what
it knows by then, and a job that a busy machine is slow to start has no record yet: no `by`, `own_copy` or `reviewer` (#2033).
Here the answer is asked for again until the job has a record. It is ccx's own answer: what it lacks then is missing."""
import runpy
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    from ccx import mcp_jobs
    first = mcp_jobs.Jobs._started

    def started(self, rid, *args):
        until = time.monotonic() + 40                      # the client of the tests waits a minute for an answer
        while True:
            out = first(self, rid, *args)
            if out.get("state") != "running" or "by" in out or time.monotonic() > until:
                return out
    mcp_jobs.Jobs._started = started
    runpy.run_path(str(ROOT / "ccx" / "mcp_handoff.py"), run_name="__main__")
