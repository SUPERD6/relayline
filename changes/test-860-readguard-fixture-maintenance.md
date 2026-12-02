- Tests only: the `traps` fixture in `tests/test_readguard_682.py` now turns off background git maintenance
  (`maintenance.auto=false`, `gc.auto=0`) in its own global config and skips `*.lock` when copying the repo, so a
  `git commit`'s auto-maintenance can no longer delete `.git/objects/maintenance.lock` mid-copy on macOS (#860). No
  assertion, product code or test case changed.
