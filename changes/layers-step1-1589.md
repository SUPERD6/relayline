- Internal: the helpers for JSON-lines logs moved from `memory` and `ledger` to `ccx/logfile.py`, and finding the
  repository of a worktree from `workspace` to `ccx/gitpaths.py`. The ledger no longer imports `memory` and
  `workspace`, and the queue no longer imports `workspace`. Same code, the old names still work (#1589).
- Internal: the layer check also refuses a module placed in an earlier layer than its package, and the number of old
  wrong-way imports must match exactly, so removing one always lowers it. One swapped for another in the same pull
  request still passes: that is for the review to see (#1589).
