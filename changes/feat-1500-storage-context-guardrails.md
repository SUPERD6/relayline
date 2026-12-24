- Cap older unseen handoffs listed at session start to keep start-up context bounded, and add dry-run-first
  `ccx project prune` to archive old seen handoffs/reports to `.ccx/archives/`, report stale project runs, and
  safely remove only clean, merged, inactive `ccx/*` worktrees (#1500).
