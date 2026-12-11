- Linux: after a `--check` times out or is stopped by `ccx stop`, ccx now says when processes the check started are
  still running because the kill missed them (they moved to a session or process group of their own: GNU `timeout`
  and its command, a test server started with `start_new_session`, a daemon; #959). ccx does not end them. The check's
  `tail` gets `; N process(es) it started are still running (ccx did not end them; see check.tree_job in run.json)`
  (`at least N`, or `ccx could not finish checking ...`, when the look ran out of time); before, it said nothing when
  such a process held no output pipe, and "some of its processes may still be running" when it did. The pids, start
  times and program names (`comm`) are written only into the run record's `check.tree_job`, never into the `tail`,
  which also reaches a sub-agent's retry prompt; the list may hold a process the check did not start, so check the
  start time and name before ending any. How: every check's environment carries a new random `CCX_CHECK_TREE` value
  (appended after a colon when one is already there), and after a timeout or stop ccx reads `/proc` for at most
  2 seconds, read only, for processes started since the check began that still carry it. Costs: a timeout or stop
  can take up to 2 seconds longer; the check sees one more environment variable, different every run; ccx reads the
  environment of the same user's processes started during the check. A normal end looks at nothing. Where `/proc`
  cannot be read as ccx's own (another pid namespace, no `NSpid` before Linux 4.1, no `dir_fd`), nothing is looked
  at, the `tail` is as before, and `check.tree_job` says why on every check. Windows and macOS are unchanged.
  Nothing was removed.
