- `ccx uninstall --apply` no longer leaves files of its own beside the settings of the AI tools: a `.ccx-backup-` copy goes when
  all it holds is in the file still or was written by ccx, and so do an empty file ccx made and a folder that held only its links.
  Before it changes a file it makes a copy, and keeps that one where you had written something into ccx's part. Any other copy
  stays and is named, as do your records; copies with parts an older ccx wrote stay too (#2363).
- The list also names the conversations of jobs that `ccx archive` moved out of Claude Code's list, which nobody was told of
  before, and how to have them back without ccx; and what ccx keeps beside the DeepSeek app's file.
- The list at the end has one command that deletes the records, for when you want none of them; the install page has the steps and
  says what stays and why. Jobs and lists still at work are named first, and ccx waits up to a minute for its own background look
  at the AI tools, which could write in the records while you delete them.
