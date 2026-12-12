- `ccx autonomy merge --apply` (the L2 auto-merge) now checks the commit it just made, not only the working tree it
  looked at before committing: the committed tree must equal the run's `checked_tree` (compared with every `.ccx/`
  folder left out, as `checked_tree` is), otherwise nothing is merged, the reason is printed, and the commit stays on
  the branch (nothing is rolled back or deleted). What is merged is that commit's sha, not whatever the branch is at
  by then, so a commit added to the branch afterwards is not carried along. The commit step itself no longer ignores
  a failed `git add -A` (it stops and says so), and no longer lets `status.showUntrackedFiles=no` hide new files from
  it. `ccx q accept` shares the commit step and gets those two fixes; its merge is unchanged. No new command, option
  or setting. Known limit: the stretch between the check returning and its fingerprint being taken is still open
  (closing it takes running the check and review on an immutable snapshot). (#1077)
- tests: `test_autonomy_commit_window_1077.py`.
