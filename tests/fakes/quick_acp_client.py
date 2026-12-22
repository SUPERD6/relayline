"""ccx/agents/acp_client.py with a short SILENT_S and RATE_LIMIT_S: what it does after a minute of
silence or of refusals, in a test."""
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from ccx.agents import acp_client  # noqa: E402

acp_client.SILENT_S = 0.6
acp_client.RATE_LIMIT_S = 1.0
sys.exit(acp_client.main(sys.argv[1:], own_group=os.name != "nt" and os.getpgrp() == os.getpid()))
