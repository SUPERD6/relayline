- One line of a session file that is damaged, nested too deep or in a form ccx does not know no longer costs the rest: the
  handoff written from a conversation, `ccx peek`, the shared context a task gets, the lead's usage in `ccx report`,
  `ccx stats --summary`, `ccx lead` and `ccx trial report`, and the check whether somebody is in a Codex conversation before `ccx send`
  leave out that line and read on. The handoff, `ccx peek` and these reports say how many lines or files that was
  (`lines_not_read`, `unreadable_lines`, `claude_lines_unread`). Before, one such line ended the command, or all of Claude's usage was
  left out (#1026, #1037).
- A message with U+2028 in it is read as one line in handoffs and in the size of Claude's last turn; before, it was cut in two and lost.
