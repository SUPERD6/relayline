- Claude read mode: with `[claude_subagent] read_guard` on, the sub-agent's environment now has
  `CLAUDE_CODE_DISABLE_GIT_INSTRUCTIONS=1` (#805). Claude Code builds the git snapshot in its prompt by running git
  itself at start-up, which is not a Bash call: the read-mode hook never sees it and Claude Code's own `GIT_CONFIG_*`
  replace the #768 entries, so a program named by the task repo's git config (a `filter` driver was measured, #792)
  could run before the sub-agent did anything. With the variable that call no longer happens. The value is forced to
  `1` even if the caller's environment has another one. Cost: the prompt no longer has the branch, `git status` and
  the last commits from the start. `read_guard = false` restores it; write mode, Codex and dsh are unchanged; no new
  switch and no new run.json field (`read_git_env` already says whether the environment part is on). Measured with
  Claude Code 2.1.316 on Windows only; whether `core.fsmonitor` and `post-index-change` run at that step, Linux/macOS
  and later versions are not verified (see `docs/threat-model.md`).
