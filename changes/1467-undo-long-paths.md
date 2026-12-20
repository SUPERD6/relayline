- On Windows, `ccx undo --apply` moves new files into long recovery paths under `.ccx/undo/` even when the
  usual Windows path limit is in effect. Each move rechecks the parent folders and preserves existing copies.
  Reported paths stay readable (#1467).
