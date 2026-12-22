- Antigravity can be told at the start of a conversation that another tool, or its own earlier conversation, stopped
  mid-task in this folder (#610, experimental, not yet run by a real Antigravity). `ccx mem delta --as antigravity`
  is its SessionStart hook: it shows only the takeover notice, a handoff written to Antigravity or `any`, and one line on
  an unread handoff to another tool, as Antigravity's `injectSteps` JSON, and prints nothing when there is nothing to take over. It is installed only when
  the person turns on `hooks.antigravity_start` (default false) and runs `ccx sync --apply`; ccx then writes only its
  own `ccx-takeover` group in `~/.gemini/config/hooks.json`; `false` plus a sync, or `ccx uninstall`, takes it
  out. A new adapter field `start_notice` marks such a tool.
