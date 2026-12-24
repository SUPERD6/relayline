- Tests: four that failed now and then for reasons of their own (#1957, #1942, #1961, #1962). `tests/test_one_account_day.py`
  ends a ccx only once its fake agent has nothing more to print, so the agent stays although nobody reads it, and compares
  eight parts taken at the same moment to five decimals, since the order in which they are added up decides the sixth. The
  drill in `tests/test_recovery_drills.py` reads the fake Codex's session file again when Windows has it locked for a write. The
  clean-up of `tests/test_ccx.py` waits for the archive worker that a session start made in the test's own process leaves
  behind, and names the files that are still there when a folder cannot be removed.
