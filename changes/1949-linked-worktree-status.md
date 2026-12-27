- `ccx project close` now counts runs in worktrees reached through a `.ccx/worktrees` link outside the project.
  It names runs that clearing a merged worktree would prevent you from undoing or resuming. When ownership is
  uncertain, it leaves output and conversations in place and refuses to close while the run is active (#1949, #1956).
