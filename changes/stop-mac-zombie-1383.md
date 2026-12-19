- `ccx stop` on macOS: a sub-agent or queue runner that has ended but is not yet reaped by its parent now counts as
  exited. libproc was asked without the flag that finds such a process, so the exit proof from #1342 never came and
  the stop answered `stop_unknown` (exit 2). Fixes #1383.
