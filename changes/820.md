- A run killed while it continued an earlier Claude session is now closed with that attempt's own spend only.
  `recover.close_dead` read the session's whole transcript, so the earlier attempts' requests were summed in (and a
  Haiku request over 100k tokens counted 5x again). New `reqstats.attempt_lines(stdout, sid, cwd, since)` returns the
  transcript's assistant rows stamped at or after the attempt's start (`current.t0`), or `stdout`'s lines when there is
  no transcript or nothing in the window; `close_dead` also reads the transcript once instead of twice. A row with no
  readable timestamp is kept; no command, option, config key or ledger field is added or removed (#813, refs #811).
