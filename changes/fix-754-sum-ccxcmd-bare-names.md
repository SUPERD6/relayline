- fix(security): on Windows `ccx sum -- <cmd>` and `bin/ccx.cmd` no longer start a bare program name from the current
  directory (#754). `ccx sum` started argv[0] as given, and CreateProcess searches the parent's (ccx's) current
  directory first unless ccx's own environment has `NoDefaultCurrentDirectoryInExePath`; in a task repo a planted
  `tool.exe` ran in place of the one on PATH. `ccx/summarize.py::start_argv` now resolves a name with no directory
  through `runners.which` (PATH only, absolute result) and reports "not found on PATH ... write `.\name` to run a file
  here" (exit 127, nothing started) when it is not there. An explicit path (`.\tool`, `C:\x\tool.exe`) is used as
  given. A bare name that resolves to a `.cmd`/`.bat` goes through `launch_argv` like an agent CLI shim (a real npm
  entry such as `node npm-cli.js` when one exists, else the shim through cmd.exe as before), with one change: an
  argument holding `& | % ^ < >` or a line break is refused with a message instead of being cut there by cmd.exe.
  `--shell` and every non-Windows platform are unchanged. `bin/ccx.cmd` ran a bare `python`, which cmd.exe looks for in
  the current directory first; it now finds `python.exe` with the `%~$PATH:` form (PATH only), checks the version with
  that path and clears its helper variable before starting ccx, so ccx gets the environment it was given. A
  `python.bat`/`python.cmd` shim on PATH (for example pyenv-win's) is no longer found by that script: run
  `python ccx.py` instead. `bin/ccx.cmd` is tracked in the repository but not part of the PyPI package (`pyproject.toml`
  lists no `bin/` data), and the plugin's hooks run `bin/ccx` through `sh`; it only matters when ccx is used from a clone
  on Windows. Measured on Windows 11 with Python 3.11.9, planted program in the current directory: with
  `NoDefaultCurrentDirectoryInExePath` absent from ccx's own environment the planted `tool.exe` ran under `ccx sum`
  and the planted `python.cmd` under `ccx.cmd` (absent from the environment handed to cmd.exe); with it set to 1 the
  one on PATH ran; after the change the one on PATH runs in both cases. No command or option removed. Not verified:
  Python 3.12/3.13; a relative or empty PATH entry you wrote is still searched by `bin/ccx.cmd`; `ccx sum --shell` is
  not covered. `docs/threat-model.md` (EN and ZH, the #727 row) is updated.
