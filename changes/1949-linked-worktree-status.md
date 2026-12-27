- `ccx project close` now counts runs in worktrees reached through a `.ccx/worktrees` link outside the project.
  It refuses to close while they are active and names runs that clearing a merged worktree would prevent you
  from undoing or resuming (#1949, #1956).
