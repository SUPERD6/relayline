- Antigravity's own conversation logs (`brain/<conversation>/.system_generated/logs/transcript.jsonl`, found through its
  summary index) are now read for the takeover notice and for `ccx handoff --from-transcript antigravity --print`, so a
  Claude Code or Codex lead opening a folder where Antigravity stopped mid-task is told where it stopped, with the
  goal, last words, files written and failed commands (experimental, written from record shapes; #1220). Its usage
  is still not read: spend and stats keep saying Antigravity's sessions are not read. A new adapter field
  `handoff` names a reader for `--from-transcript` alone.
