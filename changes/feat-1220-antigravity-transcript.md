- Antigravity's own conversation logs (`brain/<conversation>/.system_generated/logs/transcript.jsonl`, found through its
  summary index) are now read for the takeover notice and for `ccx handoff --from-transcript antigravity --print`, so a
  Claude Code or Codex lead opening a folder where Antigravity left a turn unfinished is told so once, read-only
  ("it may still be running, ask first": no stop record has been seen, so it never says "stopped"), and the
  handoff gives the goal, last words, files written and failed commands (experimental, written from record shapes;
  #1220). Its usage is still not read: spend, stats and `ccx mem suggest` keep leaving Antigravity out. A new adapter
  field `handoff` names a reader for `--from-transcript` alone.
