- `ccx project close`: a project that is over is put away in one step. It lists what there is and what is unfinished, and says
  first which runs can no longer be undone once merged worktrees are cleared; `--apply` packs handoffs, reports and printed
  output, archives the conversations of finished runs and clears those worktrees. It refuses while a run is at work, and with
  something unfinished unless `--anyway`. `ccx project reopen` gives everything but the worktrees back. `ccx projects` leaves
  closed projects out (`--closed` lists them).
