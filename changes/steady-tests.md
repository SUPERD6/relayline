- Tests: two that failed now and then for reasons of their own (#1957, #1942). `tests/test_one_account_day.py` kills a ccx only
  once its fake agent has nothing more to print, so the agent stays although nobody reads it; the drill in
  `tests/test_recovery_drills.py` reads the fake Codex's session file again when Windows has it locked for a write.
