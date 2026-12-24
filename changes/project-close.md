- `ccx project close`: a project that is over is put away in one step. It lists what there is and what is unfinished, and says
  first which runs can no longer be undone once merged worktrees are cleared; `--apply` packs handoffs, reports and printed
  output, archives the conversations of finished runs and clears those worktrees. It refuses while a run is at work, and with
  something unfinished unless `--anyway`. `ccx project reopen` gives everything but the worktrees back. `ccx projects` leaves
  closed projects out (`--closed` lists them).
- `ccx project prune` and `ccx project close` list the worktrees ccx never clears because it did not make their branch or
  folder (`worktrees_you_decide`): how big each is, whether it holds work, and the git command for those that hold none and that
  no run needs.
- `ccx project prune --apply` leaves a worktree that an unfinished run or piece of the queue needs, one made for a piece of
  another project's queue in the same repository, one whose run has no record that can be read, one whose commits are merged here
  and not pushed, and one with a submodule (git refused that one with an error).
- `ccx project prune` looked at the main folder instead of each worktree when `GIT_WORK_TREE` was set in the environment, and with
  `--apply` could remove a worktree with an ignored file that existed only there. Git is now asked without those variables, and
  `ccx project prune`, `close` and `reopen` act on the project of the folder they are given, whatever `GIT_DIR` says.
- Runs of a project inside another one no longer count as the outer project's in `ccx project prune`.
