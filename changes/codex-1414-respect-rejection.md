- Ordinary `ccx q accept` now rechecks the piece and its dependencies before merging and recording a verdict.
  A rejection during a joint check stands. The final write locks the relevant verdicts and queue.
  Busy verdict writers now ask for a retry. If recording fails before a verdict was saved, ccx tries to
  undo only the current merge. A possibly partial write leaves the merge available for recovery (#1414).
