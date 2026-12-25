- Fix (#1997, Windows): with only a hand-made `ccx.cmd` on PATH, Git Bash, where Claude Code runs its commands, did not
  find `ccx`. `ccx sync --apply` (also in `ccx setup`) now writes a small `ccx` beside it that starts the same ccx. A
  later sync rewrites that file when the `ccx.cmd` changed, and removes it when it hides the ccx that PowerShell and cmd
  start or when the `ccx.cmd` can no longer be read. A name that is taken is left alone; a `ccx.cmd` that does more than
  start ccx is said and not guessed; `ccx doctor` shows what is missing; `ccx uninstall --apply` removes the file, not one
  you added lines to. `ccx sync --only` takes `command` for this part
  alone. Nothing of this happens for installs by pip, pipx or uv, for the `bin/` folder of a clone, outside Windows, or
  with a hub in the temporary folder. On every system `ccx uninstall` now prints warnings as `ccx sync` does, and
  `ccx setup` those that come up while it makes the changes.
