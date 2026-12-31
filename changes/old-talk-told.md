- Coming back to an old conversation: when you write in it again, Claude Code or Codex is first told which other tool went on in
  this folder since you last wrote there, what you asked there, which files it changed and whether it finished, stopped or may
  still be at work, and begins its answer with that. Works in a window that was never closed, and in projects without `.ccx/`. A
  handoff left for it, and the other tool's answer to its own handoff, are told too. Each session is told once,
  and again only after you were away for 30 minutes and it worked on.
  Off with `hooks.takeover false`. Experimental: made-up session files only (#1829, #1499).
- Antigravity's start hook no longer stays silent in a conversation it has seen before: it shows a handoff written since,
  and the same line. Whether that hook runs when an old conversation is opened again is not known (#1829).
