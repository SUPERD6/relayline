- A `--check` that ccx stops waiting for (a process outside the kill still holds its output pipes: on POSIX one that
  started a session of its own, #959; on Windows one the Job Object fallback missed) now keeps what it had printed
  until then in `check.stdout.log` / `check.stderr.log` (before, both were empty); `stdout_truncated` can then be true.
  ccx reads the check's output with threads of its own instead of `communicate()` and no longer relies on CPython's
  private `Popen.stdout_thread` (#963). A normal end and an ordinary timeout give the same output as before, character
  for character; the `tail` and its "some of its processes may still be running" note are unchanged and appear in the
  same cases (now from an explicit give-up flag rather than from the output being missing). After such a give-up, POSIX
  closes the pipes within 0.2 seconds instead of at once. Nothing was removed.
