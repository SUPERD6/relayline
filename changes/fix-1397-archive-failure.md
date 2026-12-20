- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts and leaves partial restores alone.
  Resume matches the tool and session id across runs. The harness audit counts only successful archives.
  Interrupted copies preserve the original. Claude archives and restores keep both files on conflict. A shared
  archive is reusable only when readable and the live file is absent. Same-volume moves keep late writes when
  possible. When archiving to a copy, ccx keeps the original as a `.bak` for late writes. Restoring beside an
  identical live copy also preserves a `.bak`. Empty retries in old logs preserve pending restores.
  DSH retries follow the session across runs, regardless of order. A missing workspace or invalid session list
  leaves failed operations retryable. A failed Codex archive retry preserves a pending restore (#1397).
