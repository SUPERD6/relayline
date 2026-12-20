- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts. Continuing a session brings back only that
  session, even when several runs share it. The harness audit counts only successful archives.
  Interrupted copies preserve the original. Claude archives and restores keep both files on conflict. A shared
  archive is reusable only when readable and the live file is absent. If the live transcript already matches on
  restore, ccx reports a separate `.bak` path. Empty retries in old logs preserve pending restores.
  DSH retries follow the session across runs, regardless of order. A missing workspace or invalid session list
  leaves failed operations retryable. A failed Codex archive retry preserves a pending restore (#1397).
