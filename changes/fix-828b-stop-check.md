- `ccx stop` now ends a running acceptance check, and the baseline comparison, with the process tree ccx started for
  it, within about a second; before, the check ran to its end (up to `defaults.check_timeout_sec`) (#828). The stopped
  check has no verdict: `check.passed` is `null` and `check.stopped` is `true` in the record and the receipt, and the
  ledger row says the same; it is not a failed check (no retry, no next rung, no `check_failed`). A stop that comes
  before the check starts means it is not started (`check.started: false`). Output printed before the stop is kept in
  the check's logs. A baseline run that is stopped is `Unknown`. The run's `kind` (`user_stopped`), `state`, `ok` and
  exit codes are unchanged; a check that had finished keeps its result; a review is still not interrupted; `ccx merge`
  and other checks outside a delegation run are unchanged. The kill is hard, so the check's own cleanup does not run.
  Known limit: on Windows a process whose parent had already exited is not found and keeps running (a Job Object is a
  follow-up); on POSIX one that started a session or process group of its own is not killed. Nothing was removed.
