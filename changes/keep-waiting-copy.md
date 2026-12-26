- `ccx project prune` and `ccx project close` no longer clear the worktree of a run that stopped to ask something or at a
  limit (quota, login, budget): it had no changes yet, so it looked done with, and `ccx resume` then failed because its
  folder was gone. `close` lists such a run as unfinished until somebody goes on with it, judges it or dismisses it (#2043).
