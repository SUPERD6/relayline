- Let the simulated background run finish writing its notification before the unreadable-record test corrupts its
  run file, so teardown cannot race that write (#2289).
