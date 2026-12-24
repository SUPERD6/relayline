- On Windows, `ccx undo --apply` moves new files into long recovery paths under `.ccx/undo/` even when the
  usual Windows path limit is in effect. Each move holds the parent folders in place and preserves existing
  copies. The result lists files that could not be moved and includes the Windows error number when available.
  Reported paths stay readable (#1467).
