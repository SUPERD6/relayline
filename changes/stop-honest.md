- Linux, macOS: `ccx stop`, a time limit and a cap ask the sub-agent to end (`SIGTERM`) and kill what is left after 3
  seconds, instead of killing at once. A command it had started in a session of its own is out of reach of that:
  `ccx stop` said `stopped: true` while it went on writing in the folder. Now such programs are named, not ended:
  `ccx stop` answers `stop_unknown` (exit 2) with `left_running.others`, the page says so, and the run record and the
  receipt of a run that was stopped have them too. `ccx stop --all` asks all runs at once
  before it waits for each. Windows is unchanged. Not tried with a real CLI (#2037).
