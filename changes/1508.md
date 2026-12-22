- Tests: the grant test for `q run --bg` waits for the background batch to end before queueing another piece, so a
  slow runner no longer lets that batch pick it up (#1506). The grants doc says a recorded queue grant's batch runs
  pieces added while it runs.
