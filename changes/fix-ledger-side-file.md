- When `ledger.lock` cannot be had (busy past its wait, or its file cannot be opened), a ledger row is no longer
  appended without the lock, where two such appends could interleave into a damaged line that every reader skips. It
  goes to a file of its own under `<hub>/ccx/state/ledger-side/` instead (written to a `.tmp` and renamed, carrying a
  `side_id`, how many lines the ledger had then and a fingerprint of its last one). Every ledger reader (`ccx stats`,
  report, the spending caps, the sweep and `append_once`, `ccx ui`, `ccx now` and the workbench) reads those rows as
  ledger rows, where they were written: a verdict or a dismissal kept aside does not overrule one the lock's holder
  wrote after it, and a row is counted once even when a merge could not delete its file. The next write that gets the
  lock (an append, `append_once`, `repair --apply`) merges them in at that place (a plain append when nothing was
  written since; otherwise the ledger is rewritten from a copy, `ledger.jsonl.bak-merge`) and deletes the files. `ccx
  doctor` says how many wait. A lock file that never opens (a folder in its place, no permission) is said on stderr
  with what to fix, and the rows keep going to side files; if even the side file cannot be written, the append raises
  instead of dropping the row (#1679). A side file with a damaged line does not stop later writes: its bytes go into the
  ledger as they are and are counted as unreadable. In a session hook the wait for the lock is the hook's short one.
  Not covered yet: the scripts that read `ledger.jsonl` directly
  (`scripts/eval/*` and the like) do not see rows still waiting in side files.
