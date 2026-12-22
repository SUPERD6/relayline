- Internal: the helpers for JSON-lines logs moved from `memory` and `ledger` to `ccx/logfile.py`, and finding the
  repository of a worktree from `workspace` to `ccx/gitpaths.py`. The ledger no longer imports `memory` and
  `workspace`, and the queue no longer imports `workspace`. Same code, the old names still work (#1589).
