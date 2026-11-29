- eval(r5, batch): with `--jobs` > 1, work started outside the run (pytest, another eval) that the watcher sees is now
  written to every unit running at that moment, not only to the unit that ends next (`r5.UnitWatch`, used by both
  scripts; `preflight.Watch`, which P4 and P13 use, is unchanged). A unit's own end-of-unit "busy" check is also given to
  the units still running. A row that overlapped the work is now `env_clean=false` where it used to stay true (Fixes #519).
- Difference from the registered `env_clean` definition (not a retro edit): the definition ("the machine did not change
  during the unit") is unchanged; only the bookkeeping under `--jobs` > 1 catches rows it used to miss. `--jobs 1` and
  P4/P13 behave as before. No round-2 row is affected (round 2 used neither r5 nor batch with `--jobs` > 1).
