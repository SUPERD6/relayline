- Codex session files that are compressed (`rollout-*.jsonl.zst`) are still not read, but ccx now says so (#904):
  `ccx report`, `ccx stats --summary`, `ccx lead`, `ccx send --to codex --list` and `ccx handoff --from-transcript
  codex` report how many were passed over (`codex_compressed_unread`; also a line on the dashboard, in the handoff
  text and in the "no session file found" error). Output without such files is unchanged.
