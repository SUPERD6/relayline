- One line of a session file that is damaged, nested too deep or in a form ccx does not know no longer costs the rest: the
  handoff written from a conversation, `ccx peek`, the shared context a task gets, Claude's usage as the lead in `ccx report`,
  `ccx stats --summary`, `ccx lead` and `ccx trial report`, and the check whether somebody is in a Codex conversation before `ccx send`
  leave out that line and read on. The handoff, `ccx peek` and these reports say how many lines or files that was
  (`lines_not_read`, `unreadable_lines`, `claude_format_unread`). Before, one such line ended the command, or all of Claude's usage was
  left out (#1026, #1037).
- A number of tokens that cannot be one (below 0, or 10^15 and more) is not counted, but said to be of a form ccx does not know;
  before, it could end `ccx report` or `ccx lead`.
- One Codex session file whose first line has an unknown form no longer ends the search for this folder's conversation.
- A message with U+2028 in it is read as one line in handoffs, in the size of Claude's last turn and in what Claude Code and
  Codex print at the end of a run; before, it was cut in two and lost, and with Claude the usage of the run too.
