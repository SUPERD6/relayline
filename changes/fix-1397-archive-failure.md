- When an archive or restore fails, `ccx archive` exits 1 and lists the affected sessions under `failed`. Retry with
  `ccx archive --apply` for archives or `ccx archive --restore <run>` for restores. Sessions that succeeded are skipped.
  Session-start cleanup stops retrying a run after three failed attempts. Continuing a session brings back only that
  session, even when several runs share it. The harness audit counts only successful archives.
  Interrupted copies preserve the original and any previous copy. Claude restores keep both files on conflict and
  report a separate `.bak` path when the live transcript already matches the archive. A missing DSH workspace keeps
  failed archives and restores retryable. A failed Codex archive retry preserves a pending restore (#1397).
