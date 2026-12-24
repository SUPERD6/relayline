- Ordinary `ccx q accept` rechecks the piece and its dependencies before merging and recording a verdict.
  A rejection during a joint check stands, including on the latest resume of an unverified piece or a dependency.
  If a run identified during acceptance becomes unreadable, ccx stops that piece. It can accept a passing repair
  even when the earlier rejection reached only the run record.
  In that case `q done` and its preview use the same repair as ordinary acceptance. Before saving a manual
  decision, ccx rechecks the queue item and its runs under lock. An unreadable repair cannot redirect the verdict
  to an earlier run. ccx remembers confirmed resumes even when a ledger row lacks the working directory.
  `q accept --dry-run` leaves the run folders untouched.
  Queue approvals name the run they cover. A dependency cannot switch runs during acceptance, even after
  a restart. If an older approval cannot be matched to a repair, confirm the repair with `q done`.
  The final write locks the relevant runs and the queue. Publishing a resume takes its parent's verdict lock
  before the new run becomes visible. A competing command that times out must retry.
  If `q done --ok 1` confirmed the same delivery while checking this piece or an earlier one in the batch,
  ordinary acceptance keeps the manual verdict and note. A changed piece or a rejected dependency still stops acceptance.
  If saving fails, ccx checks the run before unlocking. It tries to undo only the current merge when no verdict
  was saved and keeps the merge for recovery when a partial write is possible (#1414).
