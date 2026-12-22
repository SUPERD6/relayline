- The session start's history-wide work moved out of the hook (#1689): the probable verdicts and the ability
  table (still every 10 minutes, with the expired `ccx now` reader files), the benchmark, project-catalog and
  new-models checks, and the two counts it shows (runs
  waiting for you, projects in the catalog) run in a small detached process with its own lock
  (`ccx/start_summary.py`, `start-summary.lock`; not the archive worker), started as `ccx mem delta` begins. The
  hook reads what it wrote (the waiting count's cache, `ccx/start-summary.json`), and each count says when it was
  taken. The waiting count is taken again on the spot, as in #1520, when the ledger changed or it is over 10 minutes
  old; the project count when the catalog changed or the summary is over 6 hours old (then the hook also does the
  upkeep). While the process still holds its lock the next start starts no second one; it gives up after 5 minutes.
  When the one an earlier start began left without writing, the hook does the upkeep itself. In those cases one line
  says why and which numbers that start counted itself. Its start finds this ccx on its own sys.path (else puts the package's parent first), so ccx/queue.py
  does not hide the standard library's `queue`. `CCX_NO_START_SUMMARY=1` keeps everything in the hook (the tests set
  it by default). The process's failures and files it cannot write go to `ccx/hook-errors.jsonl` as
  "start summary" (a second one that cannot have the lock within 0.5 s just leaves); temporary files a process that
  gave up left are removed.
