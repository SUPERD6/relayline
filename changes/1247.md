- Codex sessions in `<CODEX_HOME>/archived_sessions/` are now found too (#961): usage (`ccx report`,
  `ccx stats --summary`, the `ccx lead` list, `ccx trial report`), the quota reading, `ccx setup`'s scan and request
  counts by session id go through one finder (`usage.codex_rollouts`), one file per session name (plain before
  compressed, `sessions/` before `archived_sessions/`). Windows that hold archived sessions can show more lead and
  built-in sub-agent tokens, AE$ and quota readings than before.
- `ccx handoff --from-transcript codex` and `ccx fresh` can now pick a compressed (`.jsonl.zst`) or archived Codex
  session when the machine has a zstd decoder (#904): the one named by `--session`, else the newest of up to 20
  compressed files whose first line names this folder, decoded within 30 s. Files not looked at or not readable are
  counted as before; the handoff is written from what could be read. The session-start hook still decodes nothing.
- `ccx stats --summary` and the `ccx lead` list add `codex_unread_note` next to `codex_compressed_unread`: a sentence
  saying the Codex numbers are low by the files that could not be read.
