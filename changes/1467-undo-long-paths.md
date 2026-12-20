- On Windows, `ccx undo --apply` moves new files into long recovery paths under `.ccx/undo/` even when the
  usual Windows path limit is in effect. Each move holds the parent folders in place and preserves existing
  copies. If a move fails, the result lists the files left in place and the error. Reported paths stay readable (#1467).
