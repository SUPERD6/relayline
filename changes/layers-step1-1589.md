- Internal: the helpers for JSON-lines logs moved from `memory` and `ledger` to `ccx/logfile.py`, and finding the
  repository of a worktree from `workspace` to `ccx/gitpaths.py`. The ledger no longer imports `memory` and
  `workspace`, and the queue no longer imports `workspace`. Same code, the old names still work (#1589).
- Internal: the layer check also refuses a module placed in an earlier layer than its package, and its message and test
  now hold the count of old wrong-way imports exactly, so a freed place cannot be used for a new one (#1589).
