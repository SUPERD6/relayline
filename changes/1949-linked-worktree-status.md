- `ccx project close` now counts runs in worktrees reached through a `.ccx/worktrees` link outside the project,
  including work requested by a subproject that shares the checkout. It checks Git's registration even when
  the worktree folder is missing.
  It names runs that clearing a merged worktree would prevent you from undoing or resuming. When ownership is
  uncertain, it leaves output and conversations in place and refuses to close while the run is active (#1949, #1956).
