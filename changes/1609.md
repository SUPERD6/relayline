- Codex usage that ccx cannot read is now "unknown", not 0 or a smaller number (#1564): when a Codex release renames or
  retypes a usage field, the run's cost is unknown, a stopped run is not charged a partial sum, live tokens and first-turn
  size show nothing, and `ccx report`, `ccx stats --summary`, `ccx lead` and `ccx trial report` count such session files in
  the new field `codex_format_unread`. A finished Codex run that reports no usage at all is of unknown cost too.
- Codex's words for usage, quota, model and turn end are spelled in one module, `ccx/agents/codex_log.py`; a test fails
  when another module spells them. Conversation text is still read where it was.
- The cache of compressed Codex sessions is rebuilt once: older entries took unreadable usage for 0.
