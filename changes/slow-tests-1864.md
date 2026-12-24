- `ccx stop ID` on a run whose review fix round is running answers as `ccx stop` on the fix round's own ID does: exit 0
  with `requested: true` when the request is in and the round's check has not ended yet. It asked the round a second
  time as one of the run's children and then said `stop_unknown`, exit 2, for the same request (seen on a slow Windows
  machine, #1864). Runs the fix round started are still stopped and listed under `children`.
- Tests no longer depend on how fast the machine is (#1864): git 2.56's background clean-up deleted a worktree
  folder a test had half written (two test files), a test asked for a job's end before the job had closed, and one allowed no rounding
  in what is left of a time limit.
