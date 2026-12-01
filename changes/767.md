- Claude read mode now adds `Write Edit NotebookEdit` to `--disallowed-tools` (#734; `[claude_subagent]
  read_deny_write_tools = true`, `false` restores the old start). Claude Code merges `permissions.allow` from every
  settings layer and a deny outranks any allow. Measured (Claude Code 2.1.316, Windows, 2026-12-01, haiku, allow rules in
  the `--settings` layer as an approximation of `~/.claude/settings.json`): with default `--tools` a `Bash(*)`/Write/Edit
  allow changes nothing (no Write/Edit tool; ccx's Bash hook refuses `touch`, redirects, `python -c`); with the hook off
  the `Bash(*)` allow lets shell writes through; with `tools_read` widened to include Write/Edit plus the allow rules, a
  read run wrote and edited files, and with the new deny it did not. New `tests/test_read_deny_write_734.py`; the
  `claude-read` golden argv and one fork test changed. No command or option removed. A real user-layer rule, Linux/macOS
  and other Claude Code versions were not tested.
