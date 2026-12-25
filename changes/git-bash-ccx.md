- Fix (#1997, Windows): with only a hand-made `ccx.cmd` on PATH, Git Bash, where Claude Code runs its commands, did not
  find `ccx`. `ccx sync --apply` (also in `ccx setup`) now writes a small `ccx` beside it that starts the same ccx, and
  brings it up to date when the clone or the Python moved. A name that is taken is left alone, a `ccx.cmd` whose text
  ccx cannot read is said and not guessed, `ccx doctor` shows what is missing, and `ccx uninstall --apply` removes the
  file unless you changed it. `ccx sync --only` takes `command` for this part alone. Nothing changes for installs by pip,
  pipx or uv, for the `bin/` folder of a clone, outside Windows, or with a hub in the temporary folder.
