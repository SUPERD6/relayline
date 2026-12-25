- `tidy.auto` puts nothing away while the list of what was brought back is damaged or cannot be read, and `ccx project prune` says
  so: it took such a list for an empty one and could put away again what had just been brought back. The damaged list is kept, and
  `--restore` writes the list before it brings files back, so one that is cut off leaves none unnamed.
- `ccx project reopen` says that the list of closed projects was damaged, and how to get things back without it, instead of
  "was not closed".
- `ccx project prune` and `close` leave the worktrees of a moved project alone also when `.ccx-worktrees` or
  `.ccx/worktrees` is a link.
