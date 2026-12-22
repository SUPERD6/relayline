- Antigravity's own conversation logs (`brain/<conversation>/.system_generated/logs/transcript.jsonl`, found through its
  summary index) are now read for the takeover notice and for `ccx handoff --from-transcript antigravity --print`, so a
  Claude Code or Codex lead opening a folder where Antigravity left a turn unfinished is told so once, read-only
  ("it may still be running, ask first": no stop record has been seen, so it never says "stopped"), and the
  handoff gives the goal, last words, files written and failed commands (experimental, written from record shapes;
  #1220). Its usage is still not read: spend, stats and `ccx mem suggest` keep leaving Antigravity out. A new adapter
  field `handoff` names a reader for `--from-transcript` alone.
- A new conversation is now also told when an earlier conversation of the same tool in this folder stopped mid-task
  (#1693, experimental, not yet run on real sessions), not only another tool's. The conversation now starting is left out by the id in the start hook's input,
  so this needs that id: a run without hook input, `resume` and `compact` look only at other tools, as before. Its
  own unfinished turn counts only once quiet for 2 minutes and is worded as "an earlier conversation, maybe another
  window still open"; a later stop of that same turn is said again. A conversation reopened within 2 minutes of a
  crash is therefore not told (a usage-limit or error stop is, at once).
- `ccx handoff --from-transcript` no longer gives "continue" as the goal (#1694). When the session's first message only
  asks to go on ("continue", "please continue", "接着做", "好的，继续"), the goal is taken from the session it
  continued, as the takeover mark in the hub records (up to three steps back), with this session's own first request
  beyond that; without a mark, the first message that says more; and when that session is known but cannot be read,
  or there is nothing else, the handoff says plainly that the goal is not in this session and points at it.
- Antigravity can be told at the start of a conversation that another tool, or its own earlier conversation, stopped
  mid-task in this folder (#610, experimental, not yet run by a real Antigravity). `ccx mem delta --as antigravity`
  is its SessionStart hook: it shows only the takeover notice, a handoff written to Antigravity or `any`, and one line
  on an unread handoff to another tool, as Antigravity's `injectSteps` JSON, and prints nothing when there is nothing
  to take over. It is installed only when the person turns on `hooks.antigravity_start` (default false) and runs `ccx sync --apply`; ccx then writes only its
  own `ccx-takeover` group in `~/.gemini/config/hooks.json`; `false` plus a sync, or `ccx uninstall`, takes it
  out. A new adapter field `start_notice` marks such a tool.
