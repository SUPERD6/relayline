- `ccx q accept`: when somebody switches the project to another branch, or commits on the same branch, between the merge
  and the end of the joint check, the piece is no longer accepted, also when the check passed, and its merge is taken back
  (#1112). Before, it was accepted without a word, and a rollback was a `git reset --keep` on whatever was checked out
  by then: it could move another branch or drop somebody's commit. Now only the confirmed branch is moved, and only
  while it is still at that merge. The batch stops after it. Only edited or staged files: unchanged (accepted, and the
  batch stops).
- The rows of `q accept` can have `project_moved` (what happened), `warning` (what to do; notes start with `#`, a branch or
  file name that is not plain goes into no command) and `into` (the branch a merge went to when that is not the
  confirmed one). `rolled_back` and `rollback_failed` no longer mean only that the check failed; a `q_accept` ledger
  row can have the result `refused`, `project_moved`, and for a merge that went elsewhere `confirmed_into` and
  `off_target`, as `ccx autonomy merge` writes. Exit codes are unchanged; no new command, option or setting.
- Two short windows stay and are told afterwards, not prevented: a switch or commit right before `git merge` starts, and
  a commit while the piece is staged (during `git merge` or the taking back). No commit is dropped. About half a
  second more per piece on the machine it was measured on (Windows).
- tests: `test_accept_target_1112.py`.
