- `ccx autonomy merge` (the L2 auto-merge) now takes only a branch without merge commits. When the run's branch has any
  that the project's branch does not have, or git cannot count them, nothing is merged: the reason says so and gives
  the commands to look at the result and merge it by hand, and the branch and its commits stay as they are. What
  came in with a merge commit is not easy to review in a diff, so the person decides. The check (without `--apply`) and
  the merge give the same answer. A branch without merge commits is merged as before, and merge commits already in the
  project's branch do not count. No new command, option or setting.
- tests: `test_autonomy_merge_commits.py`.
