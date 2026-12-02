- security: Claude `--mode read` now also switches off the task folder's git filter drivers (#765). Before, a file with
  a `filter=<name>` attribute (from `.gitattributes`, `.git/info/attributes` or `core.attributesFile`) whose stat did
  not match the index made the allowed `git status`, `git diff --no-ext-diff --no-textconv`, `git blame --no-textconv`
  and `git ls-files -m` run the program in the repo config's `filter.<name>.clean` or `.process` (measured on git
  2.54.0.windows.1, Windows 11, 2026-12-01: all three attribute sources, `clean` and `process`; `process` wins when both
  are set; `smudge` ran under none of the allowed commands). No environment value can switch filters off as a whole
  (an empty `core.attributesFile` and `GIT_ATTR_SOURCE` each remove only one source), but a `GIT_CONFIG_*` entry per
  driver name outranks the repo config, and the names are readable first. So ccx now reads the repository-level
  `filter.<name>.clean|smudge|process` names (`git config --list -z --show-scope --includes`, scope `local` or
  `worktree`; it runs no program; a driver your own global git config defines, such as git-lfs, is left alone) before
  each read-mode Claude attempt and adds `filter.<name>.clean`, `.smudge` and `.process` = empty and `.required` = false
  for each name to the environment entries of #768 (`required=false` is needed: with the repo's `required=true` an empty
  program makes every git command fail). New run.json field `read_git_filters`: `switched off: <names>`, `none defined
  in the repo config`, `not fully switched off: <reason>` (git could not read the config, for example "dubious
  ownership", or a name cannot be written into an entry; one warning on stderr per state) or `off: ...` with
  `read_guard = false`. Same switch as the hook, `[claude_subagent] read_guard`; no new option. Cost: a filter driver
  the repo config defines does not run in a Claude read run (files are compared as git sees them without the filter),
  plus one `git config` call per attempt. Not covered: a driver added to the config after the run starts, a
  submodule's own config (one route measured, no filter started), git without `--show-scope` (before 2.26; only the
  output parser is tested), Linux and macOS (the new tests run there in CI). Commands and options: none removed;
  checked by the unchanged hook tests (`tests/test_readguard_682.py` option lists, `test_readguard_706.py`,
  `test_readguard_exec.py`). Tests: `tests/test_readguard_682.py` runs real git over nine filter repos (three attribute
  sources, `clean` / `process` / both / `smudge`, `required=true`, a dotted and a non-ASCII name) and every status,
  diff, blame and ls-files option the hook allows: no marker with the names switched off, markers without them; the
  old xfail for #765 is now a passing test.
