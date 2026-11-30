- ci: `walkthrough` workflow and `scripts/ci/walkthrough.py` (#621): on ubuntu and macOS, Python 3.11 and 3.13, a newcomer's
  path with fake CLIs only (wheel build, non-editable install, `ccx setup`, `ccx doctor`, the README's first
  `ccx run --check` in a git repo, receipt and ledger row), with per-step minutes in the job summary. Runs by hand, on
  main, and on PRs that touch setup, sync, doctor, pyproject, README or the walkthrough. No command or option changed.
