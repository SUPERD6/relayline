- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts.
  Interrupted copies preserve the original and any previous copy. Restoring a Claude transcript keeps both files on
  conflict, even if the live file appeared during the copy. A missing DSH workspace or a failed Codex archive retry
  leaves the restore available. The harness audit counts only successful archives (#1397).
