- Security: the standalone `task-checkpoint` script (`skills/task-checkpoint/scripts/checkpoint.py`) now starts every git
  call with two extra `GIT_CONFIG_*` entries after the caller's own (`core.fsmonitor=false`, `core.hooksPath` = a folder
  that does not exist), so a task folder's own `.git/config` or hooks (`core.fsmonitor`, `post-index-change`) no longer
  run during `init` (`check-ignore`) or `done` / `snap` (`git stash create`). git older than 2.31 ignores the variables.
  No option, command or output changed; the snapshot is the same commit as before (#782).
