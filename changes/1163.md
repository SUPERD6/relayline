- `ccx q accept` compares, before it merges, what landing the piece would change in the project with the piece's own diff
  from where its work started. When they differ it does not merge (`refused`, exit code 2 as for other refusals) and
  names the files and the steps to merge by hand, then `ccx q done <id> --ok 1`; `--dry-run` says the same. A clean sync
  or rebase in the worktree, and a conflict you resolved there yourself, land as before. Refused now, to be merged by
  hand: a file both sides changed that a run settled (a `ccx resume` too), a piece whose start record is gone, and, with
  a git older than 2.38, a sync made during the run.
- The hint to switch a worktree back gives the command only when that is the branch ccx made for this work; otherwise it
  says to merge by hand. The hint after a conflict says to resolve it yourself.
- No new command, option or setting; exit codes are unchanged. tests: `test_accept_own_changes.py`.
