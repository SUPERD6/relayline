- security: Claude `--mode read` no longer lets the task folder's own git config or hooks run programs through the
  allowed git commands (#682, #747). In a folder that came with its `.git`, plain `git status` / `git diff` ran the
  repo's `core.fsmonitor`, `diff.external`, `diff.<name>.textconv` and the `post-index-change` hook, and `git log` /
  `git show` ran `gpg.program` through `log.showSignature` or a `pretty.<name>` alias that expands to `%G?` (real git
  2.54, Windows, 2026-12-01). Now ccx puts `GIT_CONFIG_COUNT` / `GIT_CONFIG_KEY_n` / `GIT_CONFIG_VALUE_n` entries into
  the sub-agent's process environment (they outrank the repo config): `core.fsmonitor=false`, `core.hooksPath` at an
  empty folder under the run folder, `log.showSignature=false`, the four `gpg*.program` keys at a program that does not
  exist, plus `GIT_OPTIONAL_LOCKS=0`; entries the environment already has are kept. `diff.external` and textconv cannot
  be switched off from the environment (an empty or `false` value makes git run it; the driver name is not known in
  advance), so the hook now requires `--no-ext-diff --no-textconv` on `git diff` and `--no-textconv` on `git show`,
  `git blame` and a `git log` that prints a patch, and `--pretty` / `--format` take only the built-in names or a
  literal format (`format:`, `tformat:`, or anything with `%`). The refusal text says how to write the command.
  Same switch as the hook: `[claude_subagent] read_guard = false` restores the old behavior; run.json `read_git_env`
  records whether the entries were set. Cost: a custom `--pretty=<alias>` and an unflagged `git diff` are refused, and
  the repo's own textconv / external diff do not run in read mode. Commands and options: none removed (`git blame`
  now accepts `--no-textconv`). Codex read mode is its `read-only` sandbox and is not touched. Not covered:
  `filter.<name>.clean` / `.process` (#765) and ccx's own git calls in the task folder (#766). Tests:
  `tests/test_readguard_682.py` (real git, marker scripts, every listed option of `log` / `show` / `diff` / `blame`).
