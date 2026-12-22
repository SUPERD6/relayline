- Internal: the helpers for JSON-lines logs moved from `memory` and `ledger` to `ccx/logfile.py`, and finding the
  repository of a worktree from `workspace` to `ccx/gitpaths.py`, so that the ledger and the queue no longer import what is
  built on them. Same code, the old names still work (#1589).
