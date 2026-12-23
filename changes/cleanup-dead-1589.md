- A handoff left in `.ccx/handoff.md` by an old ccx, already named once at a slim session start, is not named again after
  the next handoff gives it a copy in `.ccx/handoffs/` (#1589).
- Inside: seven functions nothing in ccx called any more are gone (`pipeline.tree_changes`, `quota.claude_reading_age`,
  `learn.codex_quota`, `doctor.plugin_version_drift`, `subagents.has_parts`, `sync.codex_memory_block`,
  `autonomy.commit_worktree`), and `archive.finished_runs` is one function instead of two. No command, option or output
  changed (#1589).
