- Fix: a damaged or hand-edited record in the board or memory log no longer makes `ccx say`, `ccx reply`,
  `ccx board`, `ccx mem add/verify/show/stale/report/compact` or `ccx project compact` fail with a traceback until
  somebody repairs the file (#977). Writing commands ignore the record and leave it in the log. `ccx board` and
  `ccx mem show` print "?" for a missing sender, thread, time or label, and skip a record without words or a
  recipient with one stderr line (type names and counts, never content); one without a numeric id / seq is passed
  over silently, and `journal_entries` / `ccx doctor` no longer count it.
- `ccx mem compact` / `ccx project compact` leave every line that is not a whole note in the journal as written
  (before, a line that was not valid JSON was deleted, and other damage made the command fail). `ccx reply` to a
  message with no sender is refused with a message instead of guessing a recipient.
