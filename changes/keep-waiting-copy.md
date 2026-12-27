- `ccx project prune` and `ccx project close` no longer clear the worktree of a run that stopped to ask something or before
  it was done (quota, a model that is full or not there, login, budget, time, a crash, or something on this computer):
  it had no changes yet, so it looked done with, and `ccx resume` then failed because its folder was gone. `close` lists such a run as unfinished until
  somebody goes on with it, judges it or dismisses it. A run whose AI never began, or that only looked at the work, no
  longer counts as going on with it (#2043).
