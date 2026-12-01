- fix(security): ccx's own git calls in the task folder no longer run the programs the folder's config and hooks name
  (#766). Measured (git 2.54.0.windows.1, Windows 11, 2026-12-01): in a folder that came with its `.git`, ccx's own
  `git status` / `git diff` / `git stash create` (undo snapshot, tree state, review diff, status checks, relay snapshot,
  project root) ran `core.fsmonitor` and the `post-index-change` hook before and after every run, in every mode, whatever
  the sub-agent did. Now each such call takes its environment from `ccx/gitenv.py::env_for`: read-only commands (status,
  diff, rev-parse, ls-files, log, show, `config --get`, `stash create`, ...) get the entries a Claude read-mode sub-agent
  gets (`core.fsmonitor=false`, an empty hooks folder, no gpg program, `diff.submodule=short`, `GIT_NO_LAZY_FETCH=1`,
  `GIT_ALLOW_PROTOCOL=none`, `GIT_OPTIONAL_LOCKS=0`, built by `readguard.git_guard_env` so a key added there reaches
  these calls too); every other command (`worktree add`, `add`, `commit`, `merge`, `fetch`) gets only
  `core.fsmonitor=false`, so your own commit and checkout hooks and the fetch transport keep working. The diffs ccx
  prints (review, fix round, transcript) now carry `--no-ext-diff --no-textconv`. `core.fsmonitor=true` (git's built-in
  daemon) is kept. On by default; `[git] guard_own_calls = false` (`ccx config set git.guard_own_calls false`) restores
  the old behavior, for a `core.fsmonitor` that is a Watchman hook and made ccx's git calls slow. Not covered: the
  `post-checkout` hook of `git worktree add`, `filter.<name>.clean` (#765), the git commands a `--check` or the
  sub-agent runs, and the standalone `task-checkpoint` skill script (#782); see `docs/threat-model.md`. No command or
  option removed. Tests: `tests/test_gitenv_766.py` (real git, marker scripts, a control per path).
