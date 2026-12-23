- Internal: how a Claude sub-agent is started (its slim flags, what a read run is denied, the version checks behind the
  read guard and `--setting-sources`) moved from `ccx/delegate.py` to `ccx/agents/claude_start.py`, next to the rest of
  what is Claude's own. Behaviour unchanged (#1589).
