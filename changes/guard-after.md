- After every job that may change files ccx now also compares the main branch of the repository here, its own settings, what was said yes to
  and the records of earlier jobs with what they were before. When one changed and ccx has no note of a command for it, the job is no
  ordinary done (`changed_outside`): the receipt says what changed and who it was, or that ccx cannot tell, and "waiting for you" lists it
  (`ccx held "FOLDER" --kind outside --ok`). What you commit, merge or pull meanwhile stops nothing. Nothing is put back.
  A page or MCP server of an older ccx that is still open writes no such note: restart it after the update.
- A Claude sub-agent that may change files is refused the git commands that would move a main branch of the project, where it writes them out
  (`main_guard` in `run.json`; Claude Code 2.1.295 or later). In a worktree of its own it commits as before.
- The threat model says that what only the person decides is held back where it goes through a ccx command, and looked at afterwards otherwise.
