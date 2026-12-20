- Ordinary `ccx q accept` now rechecks the piece and its dependencies before merging and recording a verdict.
  A rejection during a joint check stands. If necessary, ccx tries to undo only the current merge (#1414).
