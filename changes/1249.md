- Tests and demo scripts that isolate Codex into a temp folder now move `CODEX_SQLITE_HOME` there too (`tests/conftest.py`,
  `tests/test_ccx.py` `Env`, `scripts/build_site.py`, `make_demo.py`, `ui_demo.py`, `walkthrough.py`,
  `benchmark_hook_report.py`, `tests/smoke_installed.py` and three test helpers): on a machine that sets it for good the
  test process no longer holds the real folder (#1187). `tests/test_sqlite_home_isolation_1187.py` checks this and
  fails when a test or script sets `CODEX_HOME` in a mapping without naming `CODEX_SQLITE_HOME`. No product code changed.
