- Tests: three that failed now and then for reasons of their own (#1957, #1942, #1961). `tests/test_one_account_day.py`
  ends a ccx only once its fake agent has nothing more to print, so the agent stays although nobody reads it, and compares
  eight parts taken at the same moment to five decimals, since the order in which they are added up decides the sixth. The
  drill in `tests/test_recovery_drills.py` reads the fake Codex's session file again when Windows has it locked for a write.
