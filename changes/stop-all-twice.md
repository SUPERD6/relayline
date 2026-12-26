- `ccx stop --all` asked again no longer answers that nothing is left (exit 0) while a program that a stopped run had started
  still runs: that run is under `stop_unknown` (exit 2) each time, until the program has ended (#2078; Linux and macOS). As
  before ccx only names such programs. Runs cut off by a time limit, a cap or the end of their ccx are asked about as well,
  and what the first agent of a writing run left when another went on after a limit; a server that a run left when it ended by itself is not.
  `note` says when ccx could not look at all programs. Tried with stand-in agents only.
