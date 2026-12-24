- `tidy.auto` puts nothing away while the list of what was brought back is damaged, and `ccx project prune` says so: it took such a
  list for an empty one and could put away again what had just been brought back. The damaged list is kept.
- `ccx project reopen` says that the list of closed projects was damaged, and how to get things back without it, instead of
  "was not closed".
- `ccx project prune` and `close` leave the worktrees of a moved project alone also when `.ccx-worktrees` is a link.
