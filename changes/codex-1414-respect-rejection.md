- Ordinary `ccx q accept` rechecks the piece and its dependencies before merging and recording a verdict.
  A rejection during a joint check stands, including on the latest resume of an unverified piece or a dependency.
  The final write locks the relevant runs and the queue. Competing verdict writers that time out must retry.
  If saving fails, ccx checks the run before unlocking. It tries to undo only the current merge when no verdict
  was saved and keeps the merge for recovery when a partial write is possible (#1414).
