- With `lead.slim_context` a session start now names a handoff written to this tool (or to `any`) in one line, once: who
  wrote it, its file and its first line of text. Before, a slim start said nothing of it. With no such handoff nothing is
  added, and the handoff stays unread: `ccx mem delta --as <tool> --full` still shows it whole.
- Inside: the session starts of Claude Code, Codex, their slim form and Antigravity put the handoff, relay and takeover
  lines together in one place (`start_notice.carry_on`) instead of three; the wording is the same as before. Writing a
  small JSON file in one step (`atomic_json`) moved from the relay's module to `ccx/jsonfile.py` (#1589).
