- `ccx config set tidy.auto true` (default false): once a day per project, in the background after a session start, old
  handoffs, reports and printed output of old runs go into packs that `ccx project prune --restore` opens again. Files in
  git, the newest handoff between each two tools and worktrees are left alone. `ccx project prune` shows what it last did.
