- Tests: wait for the dashboard's queue-resume child to exit before checking its refusal. Cover a busy grants
  ledger without extending the lock timeout or changing how the dashboard handles a pending action (#2165).
