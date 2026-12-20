- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts. It protects sessions in a failed
  restore request until the retry succeeds, even if another run reuses the archive. Startup can still retry
  unrelated sessions in that other run. Resuming one session successfully allows normal cleanup.
  Resume matches the tool and session id across runs. The harness audit counts only successful archives.
  Interrupted copies preserve the original. Claude archives and restores keep both files on conflict. A shared
  archive is reusable only when readable and the live file is absent. Linux and macOS prefer exclusive rename and can
  fall back to a hard link. Copies are verified before publication. In both directions, hard links, copies
  and matching files leave the original as a `.bak` for recovery and late writes. If a backup move has an uncertain
  outcome, check the reported path for the original. Ordinary moves leave no backup.
  Restore retries leave later archives in place. The audit excludes deferred archives.
  Moves and shared archives are confirmed only if the destination still names the same file after reading.
  Where the filesystem supplies a file ID, reuse and restore check the saved file across runs.
  Cleanups keep the first check of an older archive through selection and retry without changing who can restore it.
  A blocked restore remembers the file it saw, including for older archives that had no file ID.
  Empty retries in old logs preserve pending restores.
  DSH retries follow the session across runs, regardless of order. A missing workspace or invalid session list
  leaves failed operations retryable. A failed Codex archive retry preserves a pending restore (#1397).
