- **`--max-usd` stops a sub-agent while it works** (#1616). Until now the cap was looked at only between attempts, so one
  long attempt could go past it by any amount. ccx now adds up the requests the attempt has finished every 5 seconds and
  stops it once the cap is reached: what it changed stays, no other attempt or review starts, `ccx resume` goes on in its
  session. Read from the session files of Claude Code and Codex (their own sub-agents' too) and from the output of
  Antigravity and `dsh`. For Gemini CLI (usage only at its end) and for a model without a price ccx says before it
  starts that this cap cannot stop it, in `--dry-run` and on the receipt (`max_usd_late`, `max_usd_unpriced`). Over MCP
  the plan and `ccx_show` say it in one line (`cost_cap`). The next task of a conversation or a named seat does not go
  on by itself in a session the cap stopped. A run without `--max-usd` is unchanged. Tested with fake CLIs only.
