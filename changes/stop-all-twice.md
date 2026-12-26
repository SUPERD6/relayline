- `ccx stop --all` asked again no longer answers that nothing is left (exit 0) while a program that a stopped run had started
  still runs: that run is under `stop_unknown` (exit 2) each time, until the program has ended (#2078; Linux and macOS). As
  before ccx only names such programs. Runs that a time limit, a cap or a broken-off ccx ended are asked about as well; what
  a run that ended by itself left on purpose is not. Tried with stand-in agents only.
