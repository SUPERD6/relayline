"""Test-only ccx entry point for what the takeover notice says, not how fast: past its half second (takeover.STEP_S; went_on.STEP_S
is the same for an old conversation) the notice is silently left out, and a busy machine can take that long. TEST_STEP_S sets another limit. Then ccx_wait.py."""
import os
import runpy
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[1]))
    from ccx import takeover, went_on
    takeover.STEP_S = went_on.STEP_S = float(os.environ.get("TEST_STEP_S", 30))
    runpy.run_path(str(HERE / "ccx_wait.py"), run_name="__main__")
