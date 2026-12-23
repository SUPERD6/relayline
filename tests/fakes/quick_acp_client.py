"""ccx/agents/acp_client.py with a short SILENT_S and RATE_LIMIT_S: what it does after a minute of
silence or of refusals, in a test. For a busy machine, where a fake is slow to start and to go on (#1799):
FAKE_FROM_TOOL, a file that is made when the first tool call is reported; silence counts only from then on.
FAKE_RATE_LIMIT_S: another RATE_LIMIT_S."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ccx.agents import acp_client  # noqa: E402

acp_client.SILENT_S = 0.6
acp_client.RATE_LIMIT_S = float(os.environ.get("FAKE_RATE_LIMIT_S") or 1.0)
REPORTED = Path(os.environ.get("FAKE_FROM_TOOL") or ".")


class FromTool(acp_client.Client):
    def update(self, u):
        if u.get("sessionUpdate") == "tool_call" and not REPORTED.exists():
            REPORTED.touch()
        super().update(u)

    def idle(self):
        if not REPORTED.exists():
            self.heard()
        super().idle()


if os.environ.get("FAKE_FROM_TOOL"):
    acp_client.Client = FromTool
sys.exit(acp_client.main(sys.argv[1:], own_group=os.name != "nt" and os.getpgrp() == os.getpid()))
