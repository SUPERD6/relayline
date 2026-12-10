- On Windows, a `--check` that times out or is ended by `ccx stop` now also ends a process whose parent had already
  exited (an orphan `taskkill /T` cannot find): the check runs in a Job Object (#911). The check then returns about
  when the kill is done, with the output it had printed (before, such an orphan kept running and, if it held the
  output pipes, everything the check printed was lost). A check that ends by itself leaves what it started running,
  as before. If the job cannot be made or joined, the kill is the process tree alone, as before, and the run record's
  `check.tree_job` says why (not in the receipt). Programs inside a check that ask to leave a job
  (`CREATE_BREAKAWAY_FROM_JOB`) and do not fall back now fail to start; Git Bash falls back. Nothing was removed.
- A timed-out `--check` whose output was lost because a process outside the kill still held its pipes now says so:
  its `tail` is `timed out after Ns; some of its processes may still be running` (all platforms; on POSIX this is a
  process that started a session of its own, #959). `relay` still sees it as a timeout.
