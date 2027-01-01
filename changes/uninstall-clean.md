- `ccx uninstall --apply` no longer leaves files of its own beside the settings of Claude Code and Codex: a `.ccx-backup-` copy
  that says nothing the file does not say is removed, and so is an empty file that ccx made. A copy that says more stays and is
  named, as do your records. Before the list it waits up to a minute for ccx's own background look at the AI tools, which could
  write in the records while you deleted them, and a job still at work is named first. The list at the end now has one command that deletes the records, for when you want none of them;
  the install page has the steps and says what stays and why (#2363).
