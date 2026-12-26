- Linux, macOS: `ccx stop`, a time limit and a cap ask the sub-agent to end (`SIGTERM`) and kill what is left after 3
  seconds, instead of killing at once. A command it had started in a session of its own is out of reach of that:
  `ccx stop` said `stopped: true` while it went on writing in the folder. Now such programs are named, not ended:
  `ccx stop` answers `stop_unknown` (exit 2) with `left_running.others`, the page says so, and the run record and the
  receipt of a run that was stopped have them too, also when it is asked about later, and its worktree is not cleared
  while they run. `ccx stop --all` stops up to 8 runs side
  by side, so that these seconds do not add up. Windows is unchanged. Not tried with a real CLI (#2037).
- "Stop everything" on the page no longer says of a run that was still getting ready, or was at its check or review, that
  it could not be stopped: its own ccx had been told (#2055).
