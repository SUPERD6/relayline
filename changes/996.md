- `ccx say` / `ccx reply` / `ccx mem add` (and the other writers of `board.jsonl`, `journal.jsonl`, `journal-meta.jsonl`
  and `journal.archive.jsonl`) no longer glue a new record onto a last line that was cut off without its newline: a
  newline is written first, so the new record can be read. The cut-off line itself is left as it was (#987).
