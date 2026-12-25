- `ccx undo RUN --apply` takes the work of a run out of the project once it was accepted (`ccx q accept`, or `ccx autonomy
  merge`): one new commit on the branch it was put into takes back what that merge brought and nothing else. The history stays
  as it is, nothing is pushed, and the run's own copy stays. Without `--apply` it says which files that changes. Nothing is
  touched, and the answer says why with the commands to do it by hand, when the project has changes that are not committed,
  when the same places were changed since, when the project is on another branch or in the middle of a merge or rebase, when
  the branch is protected, and when the merge brought another job too. In the queue the piece is not accepted any more, what
  waits on it waits again (also the parts of a piece that was split, and what `ccx q run --lanes` had next), and `ccx q accept` says how to have it back. Files that git could not delete are named. From the page and with a grant it is only explained;
  the chat page names the command, then shows the job as undone and by which commit to have it back, and takes no later round of it in without it.
  A later round in the same copy that waits for a usage limit is named, and does not go on by itself unless the work is put back by then.
