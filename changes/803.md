- fix(security): during `ccx run --mode read` (Codex and Claude) ccx's own git calls in the task folder no longer run the
  programs the folder's config and hooks name (#766). Traced with `GIT_TRACE`, with and without `--check` and `--context`:
  the only git calls ccx makes there are the conflict checks in `ccx/git_pending.py` (`rev-parse`, `diff --name-only`,
  `status`, `check-attr`, before and after the sub-agent), and in a folder that came with its `.git` they ran
  `core.fsmonitor` and the `post-index-change` hook (git 2.54, Windows 11, 2026-12-02). They now take the Claude read-mode
  sub-agent's git environment (`readguard.git_guard_env`), under the same switch, `[claude_subagent] read_guard`
  (`false` restores the old behavior). Cost: in a read run ccx's own `status` / `diff` no longer use your fsmonitor to go
  faster and do not refresh the index. Write mode is unchanged on purpose (its sub-agent runs the repository's code
  anyway), as are commands that start no sub-agent (`ccx ui`, the project list); see `docs/threat-model.md`. No command
  or option removed. Tests: `tests/test_read_run_git_766.py` (through `ccx run`, real git, marker scripts, a control per
  case).
