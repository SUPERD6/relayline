- fix(security): new switch `[check] no_cwd_exe` (`ccx config set check.no_cwd_exe true`, **default off**, Windows only)
  for acceptance commands (#753). cmd.exe looks for a bare program name in the current directory before PATH, and the
  directory of a `--check` is the task repo or worktree, so a `git.bat` or `ruff.cmd` the repo carries runs instead of
  the real one. With the switch on, `ccx/workspace.py::run_check` adds `NoDefaultCurrentDirectoryInExePath=1` to the
  environment it hands to cmd.exe (the `env=` of the check; cmd.exe reads that one, not ccx's own) and the planted file
  is not found. Cost: a check that needs a program in the repo root by its bare name fails and must be written
  `.\name`; when a failed check's first word is such a file and is not on PATH, ccx adds a line saying so to the
  check's stderr. Off, the environment is exactly what it was. Measured on Windows 11 with Python 3.11.9: with the
  variable absent from the check's environment a planted `tool.cmd` wins over the one on PATH; with it set to 1 the one
  on PATH runs. Why off: no README or `docs/` line says acceptance commands are immune to same-named programs in the
  repo, so the security-fix exception in `docs/engineering-standards.md` section 4 does not apply (see the decision
  row). No command or option removed; Linux and macOS unchanged. Not verified: Python 3.12/3.13 (same cmd.exe
  behavior, not run here); the Bash path (found by absolute path) was not tested against a planted program. Docs:
  `docs/check-shell.md`, `docs/advanced.md` (EN and ZH), `docs/threat-model.md` (EN and ZH, the #727 row).
