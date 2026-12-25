- `ccx q accept` also takes the id of a run nobody queued (`ccx run --worktree`): merged, checked on the merged code and taken
  back when the check fails, like a piece of the queue. Uncommitted edits of yours, a conflict, or a later run nobody looked
  at stop it before anything changes.
- A run judged right (`ccx verify RUN --ok 1`) whose change is still only in its own worktree no longer disappears from
  `ccx now` and the page: it waits there, with the command that puts it into the project and what stood in the way of the last
  try. `--ok 1` answers with the same (`not_in_project`). `ccx verify RUN --dismiss` takes such a run off the list and keeps
  the verdict.
- On the page, the first button of a run in its own worktree puts the change into the project (`ccx q accept`, in the
  background); "Looks right" beside it still only records the verdict. "Merge into the project" is now called "Accept into the project".
- Each accept that got as far as merging is written down in the run's `events.jsonl`: by whom, into which branch, from which commit, or why not.
